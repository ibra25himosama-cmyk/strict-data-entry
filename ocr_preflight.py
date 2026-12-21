"""Read-only preflight & readiness checker for OCR Universal Core 8.12.0.

Checks file existence, extension, size bounds (100 MiB), image dimensions/megapixels
(20 MP), optional DPI metadata & quality_round5 assessment, and PDF page bounds (50 pages)
without running Tesseract OCR or mutating any files.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import sys as _pg_sys
_pg_root = str(Path(__file__).resolve().parents[0])
if _pg_root not in _pg_sys.path:
    _pg_sys.path.insert(0, _pg_root)
import portable_guard  # noqa: F401
from typing import Any, Dict, List, Optional

from PIL import Image

MAX_BYTES = 100 * 1024 * 1024
MAX_MEGAPIXELS = 20.0
MAX_PDF_PAGES = 50
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
PDF_EXTS = {".pdf"}


def preflight_file(
    path: str | Path,
    *,
    include_quality: bool = False,
    max_bytes: int = MAX_BYTES,
    max_megapixels: float = MAX_MEGAPIXELS,
    max_pdf_pages: int = MAX_PDF_PAGES,
) -> Dict[str, Any]:
    p = Path(path)
    issues: List[str] = []
    warnings: List[str] = []
    metrics: Dict[str, Any] = {"file": str(p), "name": p.name}

    if portable_guard.has_symlink_in_path(p):
        return {
            "schema": "ocr-universal-core/preflight/v1",
            "ok": False,
            "ready": False,
            "kind": "unknown",
            "issues": ["symlink_not_allowed"],
            "warnings": [],
            "metrics": metrics,
            "review_required": True,
            "execution_authorized": False,
        }

    if not p.exists() or not p.is_file():
        return {
            "schema": "ocr-universal-core/preflight/v1",
            "ok": False,
            "ready": False,
            "kind": "unknown",
            "issues": ["file_not_found"],
            "warnings": [],
            "metrics": metrics,
            "review_required": True,
            "execution_authorized": False,
        }

    size_bytes = p.stat().st_size
    metrics["size_bytes"] = size_bytes
    metrics["size_mib"] = round(size_bytes / (1024 * 1024), 4)
    if size_bytes == 0:
        issues.append("empty_file")
    elif size_bytes > max_bytes:
        issues.append(f"exceeds_max_bytes:{size_bytes}>{max_bytes}")

    ext = p.suffix.lower()
    metrics["extension"] = ext

    if ext in IMAGE_EXTS:
        kind = "image"
        try:
            with Image.open(p) as im:
                w, h = im.size
                mp = round((w * h) / 1_000_000.0, 4)
                metrics["width"] = w
                metrics["height"] = h
                metrics["megapixels"] = mp
                metrics["format"] = im.format
                metrics["mode"] = im.mode
                dpi = im.info.get("dpi")
                if isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
                    metrics["dpi"] = [round(float(dpi[0]), 1), round(float(dpi[1]), 1)]
                    if min(float(dpi[0]), float(dpi[1])) < 150.0:
                        warnings.append(f"low_dpi:{metrics['dpi']}")
                if mp > max_megapixels:
                    issues.append(f"exceeds_max_megapixels:{mp}>{max_megapixels}")
                if w < 32 or h < 32:
                    warnings.append(f"very_small_dimensions:{w}x{h}")
                if include_quality:
                    try:
                        import quality_round5
                        q = quality_round5.assess(im.convert("RGB"))
                        metrics["quality"] = q
                        if q.get("candidate") in {"blank", "blurry", "low_contrast"}:
                            warnings.append(f"quality_flag:{q.get('candidate')}")
                    except Exception as exc:
                        warnings.append(f"quality_check_unavailable:{exc}")
        except Exception as exc:
            issues.append(f"corrupt_or_unreadable_image:{exc}")
    elif ext in PDF_EXTS:
        kind = "pdf"
        try:
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            with fitz.open(p) as doc:
                page_count = doc.page_count
                is_encrypted = bool(getattr(doc, "is_encrypted", False))
                metrics["page_count"] = page_count
                metrics["encrypted"] = is_encrypted
                if page_count == 0:
                    issues.append("pdf_zero_pages")
                elif page_count > max_pdf_pages:
                    issues.append(f"exceeds_max_pages:{page_count}>{max_pdf_pages}")
                if is_encrypted:
                    issues.append("pdf_encrypted")
                elif page_count > 0:
                    sample_text = (doc[0].get_text("text") or "").strip()
                    metrics["page1_has_text_layer"] = bool(sample_text)
        except ImportError:
            warnings.append("pymupdf_unavailable_lightweight_check_only")
            raw_head = p.read_bytes()[:16]
            if not raw_head.startswith(b"%PDF-"):
                issues.append("invalid_pdf_header")
        except Exception as exc:
            issues.append(f"corrupt_or_unreadable_pdf:{exc}")
    else:
        kind = "unsupported"
        issues.append(f"unsupported_extension:{ext or '<none>'}")

    ok = len(issues) == 0
    return {
        "schema": "ocr-universal-core/preflight/v1",
        "ok": ok,
        "ready": ok,
        "kind": kind,
        "issues": issues,
        "warnings": warnings,
        "metrics": metrics,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only OCR preflight checker (v8.12.0)")
    parser.add_argument("input_path", help="Path to image or PDF file")
    parser.add_argument("--quality", action="store_true", help="Run quality_round5 assessment on images")
    parser.add_argument("--compact", action="store_true", help="Emit compact single-line JSON")
    args = parser.parse_args(argv)

    res = preflight_file(args.input_path, include_quality=args.quality)
    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
