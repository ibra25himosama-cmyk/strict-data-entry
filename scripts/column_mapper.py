"""Non-destructive bilingual Arabic/English column mapper & schema normalizer (v10.9.0).

Maps messy CSV/JSON/XLSX headers onto any `references/*.schema.json` using
deterministic Arabic orthography & English normalization. Exact alias matches
are applied deterministically; near-miss headers are surfaced as review-only
suggestions (never auto-applied); ambiguous multi-column collisions are blocked
for human review (`review_required: True`, `execution_authorized: False`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sanitize_export as se
from validate import DIGITS, strip_bidi_controls

_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ALEF_RE = re.compile(r"[أإآٱ]")
_SEP_RE = re.compile(r"[\s_\-/]+")


def _norm_header(val: Any) -> str:
    s = strip_bidi_controls(str(val or "")).translate(DIGITS).strip()
    if not s:
        return ""
    s = _AR_DIACRITICS_RE.sub("", s)
    s = _ALEF_RE.sub("ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = _SEP_RE.sub(" ", s.lower()).strip()
    return s


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def suggest_column_mapping(
    headers: Sequence[str],
    schema: Dict[str, Any],
) -> Dict[str, Any]:
    """Deterministically match headers against schema fields & aliases (read-only)."""
    fields = schema.get("fields") or {}
    if not isinstance(fields, dict) or not fields:
        raise ValueError("Invalid schema: missing 'fields'")

    alias_to_field: Dict[str, str] = {}
    field_tokens: Dict[str, set[str]] = {}
    required_fields: List[str] = []

    for fname, spec in fields.items():
        if not isinstance(spec, dict):
            continue
        if spec.get("required"):
            required_fields.append(fname)
        toks: set[str] = set()
        for raw_alias in [fname, *(spec.get("aliases") or [])]:
            norm = _norm_header(raw_alias)
            if norm:
                if norm in alias_to_field and alias_to_field[norm] != fname:
                    raise ValueError(f"Schema alias collision on {norm!r}: {alias_to_field[norm]!r} vs {fname!r}")
                alias_to_field[norm] = fname
                toks.update(norm.split())
        field_tokens[fname] = toks

    exact_mapping: Dict[str, str] = {}
    target_hits: Dict[str, List[str]] = {}
    unmapped_headers: List[str] = []
    review_suggestions: List[Dict[str, Any]] = []

    for h in headers:
        norm = _norm_header(h)
        target = alias_to_field.get(norm)
        if target:
            target_hits.setdefault(target, []).append(h)
            exact_mapping[h] = target
        else:
            unmapped_headers.append(h)
            h_toks = set(norm.split())
            if h_toks:
                best_field = None
                best_score = 0.0
                for fname, f_toks in field_tokens.items():
                    if not f_toks:
                        continue
                    inter = len(h_toks & f_toks)
                    if inter == 0:
                        continue
                    score = inter / len(h_toks | f_toks)
                    if score > best_score:
                        best_score = score
                        best_field = fname
                if best_field and best_score >= 0.34:
                    review_suggestions.append({
                        "header": h,
                        "candidate_field": best_field,
                        "token_overlap": round(best_score, 3),
                        "requires_confirmation": True,
                    })

    ambiguous_targets = [
        {"field": f, "headers": cols}
        for f, cols in sorted(target_hits.items())
        if len(cols) > 1
    ]
    # Remove ambiguous headers from deterministic exact_mapping so nothing is silently overwritten
    ambiguous_cols = {c for item in ambiguous_targets for c in item["headers"]}
    safe_mapping = {h: f for h, f in exact_mapping.items() if h not in ambiguous_cols}

    mapped_targets = set(safe_mapping.values())
    missing_required = [rf for rf in required_fields if rf not in mapped_targets]
    ok = not ambiguous_targets and not missing_required

    return {
        "schema": "data-entry-master/column-map/v1",
        "ok": ok,
        "status": "PASS" if ok and not unmapped_headers else ("BLOCK" if not ok else "REVIEW"),
        "exact_mapping": safe_mapping,
        "ambiguous_targets": ambiguous_targets,
        "missing_required_fields": missing_required,
        "unmapped_headers": unmapped_headers,
        "review_suggestions": review_suggestions,
        "review_required": True,
        "execution_authorized": False,
    }


def remap_records(
    records: Sequence[Dict[str, Any]],
    mapping: Dict[str, str],
    *,
    keep_unmapped: bool = True,
) -> Dict[str, Any]:
    """Return canonically renamed records without mutating original input rows."""
    raw_rows = [dict(r) for r in records]
    remapped: List[Dict[str, Any]] = []
    for r in raw_rows:
        out: Dict[str, Any] = {}
        for k, v in r.items():
            if k in mapping:
                target_k = mapping[k]
                if target_k in out:
                    raise ValueError(f"Column mapping collision: multiple source columns map to {target_k!r}")
                out[target_k] = v
            elif keep_unmapped:
                if k in out:
                    raise ValueError(f"Column mapping collision: unmapped column {k!r} collides with mapped target")
                out[k] = v
        remapped.append(out)
    return {
        "row_count": len(remapped),
        "source_sha256": _sha256_obj(raw_rows),
        "remapped_sha256": _sha256_obj(remapped),
        "records": remapped,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Non-destructive bilingual column mapper & schema normalizer.")
    ap.add_argument("input_path", help="Path to input .csv, .json, or .xlsx file.")
    ap.add_argument("schema_path", help="Path to target *.schema.json.")
    ap.add_argument("--sheet", default=None, help="Optional sheet name for multi-sheet .xlsx.")
    ap.add_argument("--out", default=None, help="Optional NEW .csv or .xlsx path to export canonically mapped & sanitized records.")
    ap.add_argument("--drop-unmapped", action="store_true", help="Drop unmapped columns when exporting with --out.")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)
    import portable_guard
    portable_guard.reject_symlink_path(Path(args.input_path))
    portable_guard.reject_symlink_path(Path(args.schema_path))
    if args.out:
        portable_guard.reject_symlink_path(Path(args.out))

    rows = se.load_tabular_records(args.input_path, sheet=args.sheet)
    schema_obj = json.loads(Path(args.schema_path).read_text(encoding="utf-8"))
    headers: List[str] = []
    seen = set()
    for r in rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                headers.append(str(k))

    plan = suggest_column_mapping(headers, schema_obj)
    if args.out:
        if not plan["ok"]:
            raise SystemExit(
                json.dumps(
                    {"error": "Refusing export: missing required fields or ambiguous columns", "plan": plan},
                    ensure_ascii=False,
                )
            )
        mapped = remap_records(rows, plan["exact_mapping"], keep_unmapped=not args.drop_unmapped)
        export_rcpt = se.export_clean_table(mapped["records"], args.out)
        out_obj = {"plan": plan, "export": export_rcpt, "review_required": True, "execution_authorized": False}
    else:
        out_obj = {**plan, "dry_run": True, "row_count": len(rows)}

    if args.compact:
        print(json.dumps(out_obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
