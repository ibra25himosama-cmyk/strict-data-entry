#!/usr/bin/env python3
"""
Universal Flat PDF Overlay filler for ANY non-fillable PDF (Arabic & English).

Draws verbatim text overlays at explicit (page, x, y) coordinates from a JSON spec:
{
  "font_path": "/optional/path/to/arabic_font.ttf",
  "overlays": [
    {
      "page": 1,
      "x": 100,
      "y": 700,
      "text": "أحمد العلي",
      "font_size": 12,
      "align": "left"
    }
  ]
}

Supports Arabic shaping & RTL ordering automatically when arabic-reshaper and
python-bidi are installed. Never alters or removes underlying PDF content.

Usage:
    python3 flat_pdf_overlay.py <input.pdf> <overlays.json> <output.pdf> [--json-report]
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import Any

ARABIC_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" or "\u0750" <= ch <= "\u077F" or "\uFB50" <= ch <= "\uFEFF" for ch in text)


def _shape_text(text: str) -> tuple[str, bool]:
    if not _has_arabic(text):
        return text, False
    try:
        import arabic_reshaper  # type: ignore
        from bidi.algorithm import get_display  # type: ignore

        return get_display(arabic_reshaper.reshape(text)), True
    except ImportError:
        return text, False


def _pick_font(custom_font: str | None) -> str | None:
    if custom_font and Path(custom_font).is_file():
        return custom_font
    for cand in ARABIC_FONT_CANDIDATES:
        if Path(cand).is_file():
            return cand
    return None


def apply_overlays(input_pdf: Path, spec: dict[str, Any], output_pdf: Path) -> dict[str, Any]:
    from pypdf import PdfReader, PdfWriter  # type: ignore
    from reportlab.pdfbase import pdfmetrics  # type: ignore
    from reportlab.pdfbase.ttfonts import TTFont  # type: ignore
    from reportlab.pdfgen import canvas  # type: ignore

    reader = PdfReader(str(input_pdf))
    writer = PdfWriter()
    num_pages = len(reader.pages)

    font_path = _pick_font(spec.get("font_path"))
    font_name = "Helvetica"
    if font_path:
        font_name = "StrictOverlayUnicode"
        if font_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font_name, font_path))

    overlays: list[dict[str, Any]] = spec.get("overlays", [])
    by_page: dict[int, list[dict[str, Any]]] = {}
    warnings: list[str] = []

    for idx, item in enumerate(overlays, start=1):
        pg = int(item.get("page", 1))
        if pg < 1 or pg > num_pages:
            warnings.append(f"OVERLAY_OUT_OF_RANGE: overlay #{idx} targets page {pg} (PDF has {num_pages} page(s))")
            continue
        by_page.setdefault(pg, []).append(item)

    applied = 0
    for pg_num in range(1, num_pages + 1):
        page = writer.add_page(reader.pages[pg_num - 1])
        items = by_page.get(pg_num)
        if items:
            w = float(page.mediabox.width)
            h = float(page.mediabox.height)
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(w, h))
            for item in items:
                x = float(item["x"])
                y = float(item["y"])
                raw_text = str(item.get("text", ""))
                font_size = float(item.get("font_size", 11))
                align = str(item.get("align", "left")).lower()
                shaped, _ = _shape_text(raw_text)
                c.setFont(font_name, font_size)
                if align == "right":
                    c.drawRightString(x, y, shaped)
                elif align == "center":
                    c.drawCentredString(x, y, shaped)
                else:
                    c.drawString(x, y, shaped)
                applied += 1
            c.save()
            buf.seek(0)
            overlay_page = PdfReader(buf).pages[0]
            page.merge_page(overlay_page)

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with output_pdf.open("wb") as f:
        writer.write(f)

    return {
        "ok": len(warnings) == 0,
        "output": str(output_pdf),
        "pages": num_pages,
        "applied_count": applied,
        "font_used": font_path or "Helvetica",
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Overlay verbatim Arabic/English text onto any flat PDF.")
    parser.add_argument("input_pdf", type=Path, help="Input PDF path.")
    parser.add_argument("overlays_json", type=Path, help="JSON spec file with overlays list.")
    parser.add_argument("output_pdf", type=Path, help="Output PDF path.")
    parser.add_argument("--json-report", action="store_true", help="Output JSON report.")
    args = parser.parse_args()

    spec = json.loads(args.overlays_json.read_text(encoding="utf-8-sig"))
    if not isinstance(spec, dict) or not isinstance(spec.get("overlays"), list):
        raise ValueError("overlays_json must be a JSON object containing an 'overlays' list.")

    res = apply_overlays(args.input_pdf, spec, args.output_pdf)
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "PASS_WITH_WARNINGS"
        print(f"Status: {status} | Applied: {res['applied_count']} overlay(s) -> {res['output']}")
        print(f"Font: {res['font_used']}")
        for w in res["warnings"]:
            print(f"WARNING: {w}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
