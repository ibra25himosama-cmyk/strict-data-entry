#!/usr/bin/env python3
"""Batch manuscript/notebook page preprocessor for Arabic handwriting OCR/VLM (ocr-universal-core 8.13.0).

Prepares photographed handwritten Arabic book or notebook pages before OCR/HTR/VLM transcription:
- Rejects symlinks on inputs and outputs via portable_guard
- Applies EXIF orientation normalization
- Optional RTL two-page spread splitting (--split-spreads): splits landscape spreads
  (width / height >= spread_ratio, default 1.25) in Arabic reading order:
  RIGHT page first (page_001.png), LEFT page second (page_002.png)
- Optional deskewing via advanced.deskew_image() (with graceful skip if unavailable)
- Conservative dark/blank border trimming with safety margin
- Illumination & contrast enhancement (shadow normalization via OpenCV + CLAHE when
  available, pure-Pillow autocontrast + sharpness fallback otherwise)
- Outputs sequentially numbered PNGs (page_001.png, page_002.png, ...) and an optional
  JSON manifest with execution_authorized=False, review_required=True.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

_SKILL_ROOT = str(Path(__file__).resolve().parents[1])
if _SKILL_ROOT not in sys.path:
    sys.path.insert(0, _SKILL_ROOT)

import advanced  # noqa: E402
import portable_guard  # noqa: E402

_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}


def _natural_sort_key(p: Path) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", p.name)]


def _normalize_rgb(im: Image.Image) -> Image.Image:
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or "transparency" in im.info:
        fg = im.convert("RGBA")
        bg = Image.new("RGBA", fg.size, (255, 255, 255, 255))
        bg.alpha_composite(fg)
        im = bg
    return im.convert("RGB")


def _trim_borders(im: Image.Image, *, dark_thresh: int = 35, bright_thresh: int = 248, pad_px: int = 12) -> Tuple[Image.Image, bool]:
    """Conservatively trim uniform dark scanner edges or excessive blank outer margins."""
    gray = np.array(ImageOps.grayscale(im))
    h, w = gray.shape
    if min(h, w) < 60:
        return im, False

    # A row/col is considered 'border' if >96% of its pixels are either very dark (scanner lid)
    # or very bright (uniform empty margin), while keeping at least 60% of the page area.
    row_dark = (gray < dark_thresh).mean(axis=1) > 0.96
    row_bright = (gray > bright_thresh).mean(axis=1) > 0.995
    row_border = row_dark | row_bright

    col_dark = (gray < dark_thresh).mean(axis=0) > 0.96
    col_bright = (gray > bright_thresh).mean(axis=0) > 0.995
    col_border = col_dark | col_bright

    valid_rows = np.where(~row_border)[0]
    valid_cols = np.where(~col_border)[0]
    if len(valid_rows) < int(h * 0.25) or len(valid_cols) < int(w * 0.25):
        return im, False

    top = max(0, int(valid_rows[0]) - pad_px)
    bottom = min(h, int(valid_rows[-1]) + 1 + pad_px)
    left = max(0, int(valid_cols[0]) - pad_px)
    right = min(w, int(valid_cols[-1]) + 1 + pad_px)

    if top == 0 and left == 0 and bottom == h and right == w:
        return im, False
    if (bottom - top) < int(h * 0.4) or (right - left) < int(w * 0.4):
        return im, False
    return im.crop((left, top, right, bottom)), True


def _enhance_illumination_and_contrast(im: Image.Image) -> Tuple[Image.Image, str]:
    """Flatten uneven phone-camera shadows and enhance ink-to-paper contrast."""
    try:
        import cv2

        arr = np.array(im)
        lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)

        # Gentle background shadow flattening via morphological opening/blur division
        ksize = max(31, (min(l_ch.shape) // 16) | 1)
        bg = cv2.GaussianBlur(l_ch, (ksize, ksize), 0)
        bg_safe = np.maximum(bg.astype(np.float32), 1.0)
        norm_l = np.clip((l_ch.astype(np.float32) / bg_safe) * 235.0, 0, 255).astype(np.uint8)

        # Mild CLAHE to clarify faded ink without creating noise halos
        clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
        enh_l = clahe.apply(norm_l)

        merged = cv2.merge((enh_l, a_ch, b_ch))
        rgb = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
        out_im = Image.fromarray(rgb)
        out_im = ImageEnhance.Sharpness(out_im).enhance(1.15)
        return out_im, "opencv_shadow_clahe"
    except Exception:
        out_im = ImageOps.autocontrast(im, cutoff=1)
        out_im = ImageEnhance.Contrast(out_im).enhance(1.15)
        out_im = out_im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=110, threshold=3))
        return out_im, "pillow_autocontrast"


def _find_gutter_x(im: Image.Image) -> int:
    """Locate the vertical binding gutter near the horizontal center of a two-page spread."""
    gray = np.array(ImageOps.grayscale(im))
    _, w = gray.shape
    lo = int(w * 0.42)
    hi = int(w * 0.58)
    if hi <= lo + 2:
        return w // 2
    band = gray[:, lo:hi]
    col_means = band.mean(axis=0)
    # Binding gutter is typically either the darkest fold shadow or a clean bright center margin;
    # prefer darkest shadow if noticeably darker than median, otherwise exact center.
    min_idx = int(np.argmin(col_means))
    if float(col_means[min_idx]) < float(np.median(col_means)) - 12.0:
        return lo + min_idx
    return w // 2


def _split_rtl_spread(im: Image.Image, *, spread_ratio: float = 1.25) -> List[Tuple[Image.Image, str]]:
    """Split a landscape two-page Arabic spread into [RIGHT page, LEFT page]."""
    w, h = im.size
    if h == 0 or (w / h) < spread_ratio:
        return [(im, "single")]
    gx = _find_gutter_x(im)
    right_page = im.crop((gx, 0, w, h))
    left_page = im.crop((0, 0, gx, h))
    # Arabic RTL reading order: right page first, then left page
    return [(right_page, "spread_right_rtl_1"), (left_page, "spread_left_rtl_2")]


def prep_manuscript_pages(
    source_path: str | Path,
    output_dir: str | Path,
    *,
    split_spreads: bool = False,
    spread_ratio: float = 1.25,
    deskew: bool = True,
    trim_borders: bool = True,
    enhance: bool = True,
    prefix: str = "page",
    manifest_path: str | Path | None = None,
    overwrite: bool = False,
) -> Dict[str, Any]:
    src = Path(source_path)
    out_dir = Path(output_dir)
    portable_guard.reject_symlink_path(src)
    portable_guard.reject_symlink_path(out_dir)

    if src.is_file():
        if src.suffix.lower() not in _IMG_EXTS:
            raise ValueError(f"Unsupported image extension: {src.suffix}")
        inputs = [src]
    elif src.is_dir():
        inputs = sorted(
            [p for p in src.iterdir() if p.is_file() and p.suffix.lower() in _IMG_EXTS],
            key=_natural_sort_key,
        )
        if not inputs:
            raise FileNotFoundError(f"No supported image files found in directory: {src}")
    else:
        raise FileNotFoundError(f"Source path not found: {src}")

    out_dir.mkdir(parents=True, exist_ok=True)
    pages_meta: List[Dict[str, Any]] = []
    page_counter = 0

    for img_path in inputs:
        portable_guard.reject_symlink_path(img_path)
        with Image.open(img_path) as raw_im:
            norm_im = _normalize_rgb(raw_im)

        halves = _split_rtl_spread(norm_im, spread_ratio=spread_ratio) if split_spreads else [(norm_im, "single")]
        for sub_im, split_role in halves:
            page_counter += 1
            cur_im = sub_im
            deskew_meta: Dict[str, Any] = {"applied": False, "ccw_degrees": 0.0}
            if deskew:
                try:
                    cur_im, _, deskew_meta = advanced.deskew_image(cur_im)
                except Exception as exc:
                    deskew_meta = {"applied": False, "skipped": str(exc)}

            trimmed = False
            if trim_borders:
                cur_im, trimmed = _trim_borders(cur_im)

            enhance_mode = "none"
            if enhance:
                cur_im, enhance_mode = _enhance_illumination_and_contrast(cur_im)

            out_name = f"{prefix}_{page_counter:03d}.png"
            out_file = out_dir / out_name
            portable_guard.reject_symlink_path(out_file)
            if out_file.exists() and not overwrite:
                raise FileExistsError(f"Refusing to overwrite existing output: {out_file}")
            cur_im.save(out_file, format="PNG", optimize=True)

            pages_meta.append({
                "page_index": page_counter,
                "source_file": img_path.name,
                "split_role": split_role,
                "output_file": out_name,
                "size_px": list(cur_im.size),
                "deskew": deskew_meta,
                "trimmed": trimmed,
                "enhance_mode": enhance_mode,
            })

    result: Dict[str, Any] = {
        "schema": "ocr-universal-core/prep-manuscript-pages/v1",
        "engine_version": "8.13.0",
        "ok": True,
        "execution_authorized": False,
        "review_required": True,
        "source": str(src),
        "output_dir": str(out_dir),
        "input_files_count": len(inputs),
        "output_pages_count": len(pages_meta),
        "split_spreads": split_spreads,
        "pages": pages_meta,
    }

    if manifest_path:
        mp = Path(manifest_path)
        portable_guard.reject_symlink_path(mp)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["manifest_path"] = str(mp)

    return result


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Batch preprocess photographed handwritten Arabic book/notebook pages (RTL spread split, deskew, trim, contrast)."
    )
    ap.add_argument("source", help="Input image file or directory of photographed pages")
    ap.add_argument("output_dir", help="Destination directory for numbered PNG pages (page_001.png, ...)")
    ap.add_argument("--split-spreads", action="store_true", help="Split landscape two-page spreads in Arabic RTL order (right then left)")
    ap.add_argument("--spread-ratio", type=float, default=1.25, help="Min width/height ratio to treat image as a two-page spread (default: 1.25)")
    ap.add_argument("--no-deskew", action="store_true", help="Disable automatic deskewing")
    ap.add_argument("--no-trim", action="store_true", help="Disable dark/blank border trimming")
    ap.add_argument("--no-enhance", action="store_true", help="Disable illumination & contrast enhancement")
    ap.add_argument("--prefix", default="page", help="Output filename prefix (default: page)")
    ap.add_argument("--manifest", default=None, help="Optional path to save JSON preprocessing manifest")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--compact", action="store_true")
    ns = ap.parse_args(argv)

    try:
        res = prep_manuscript_pages(
            ns.source,
            ns.output_dir,
            split_spreads=ns.split_spreads,
            spread_ratio=ns.spread_ratio,
            deskew=not ns.no_deskew,
            trim_borders=not ns.no_trim,
            enhance=not ns.no_enhance,
            prefix=ns.prefix,
            manifest_path=ns.manifest,
            overwrite=ns.overwrite,
        )
    except Exception as exc:
        res = {"ok": False, "errors": [str(exc)]}
    print(json.dumps(res, ensure_ascii=False, indent=None if ns.compact else 2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
