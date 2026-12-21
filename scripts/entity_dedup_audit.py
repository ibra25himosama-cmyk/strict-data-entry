"""Offline deterministic entity resolution & tabular data-quality auditor.

Inspired by explainable deterministic entity resolution (no blind fuzzy merges;
explicit merge receipts and refused-conflict receipts) and declarative tabular
data-quality contract profiling. Read-only: never mutates source data.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
from validate import DIGITS, strip_bidi_controls, inspect_arabic_hygiene, safe_cell
from bridge import _valid_civil_id, _valid_iban

DEFAULT_ID_FIELDS: tuple[str, ...] = (
    "civil_id",
    "passport_number",
    "iban",
    "unified_number",
    "cr_number",
)

DEFAULT_NAME_FIELDS: tuple[str, ...] = (
    "company_name",
    "full_name",
    "name",
    "vendor_name",
    "employee_name",
)

_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ALEF_RE = re.compile(r"[أإآٱ]")
_PUNCT_RE = re.compile(r"[^\w\s\u0621-\u064A]", re.UNICODE)
_WS_RE = re.compile(r"\s+")

_LEGAL_SUFFIX_PATTERNS = [
    re.compile(r"\b(?:w\.?\s*l\.?\s*l\.?|l\.?\s*l\.?\s*c\.?|k\.?\s*s\.?\s*c\.?\s*p\.?|k\.?\s*s\.?\s*c\.?\s*c\.?|k\.?\s*s\.?\s*c\.?)\b", re.IGNORECASE),
    re.compile(r"\b(?:co\.?|company|ltd\.?|limited|inc\.?|corp\.?|corporation|est\.?)\b", re.IGNORECASE),
    re.compile(r"(?<!\w)(?:ش\.?\s*م\.?\s*ك\.?\s*ع\.?|ش\.?\s*م\.?\s*ك\.?\s*م\.?|ش\.?\s*م\.?\s*ك\.?|ش\.?\s*ذ\.?\s*م\.?\s*م\.?|ذ\.?\s*م\.?\s*م\.?)(?!\w)"),
    re.compile(r"(?<!\w)(?:شركه\s+ذات\s+مسؤوليه\s+محدوده|مساهمه\s+كويتيه\s+عامه|مساهمه\s+كويتيه\s+مقفله|مساهمه\s+كويتيه)(?!\w)"),
]


def normalize_id_value(value: Any) -> str:
    """Normalize an identifier by stripping BiDi controls, converting digits, uppercasing, and stripping separators."""
    s = strip_bidi_controls(str(value or "")).translate(DIGITS).strip().upper()
    return re.sub(r"[\s\-_/]+", "", s)


def normalize_entity_name(value: Any) -> str:
    """Deterministically normalize Arabic/English person or company names."""
    s = str(value or "").translate(DIGITS).strip()
    if not s:
        return ""
    s = _AR_DIACRITICS_RE.sub("", s)
    s = _ALEF_RE.sub("ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = s.lower()
    for pat in _LEGAL_SUFFIX_PATTERNS:
        s = pat.sub(" ", s)
    s = _PUNCT_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return s


def _extract_primary_name(rec: dict[str, Any], name_fields: Sequence[str]) -> tuple[str, str]:
    for field in name_fields:
        raw = str(rec.get(field) or "").strip()
        if raw:
            norm = normalize_entity_name(raw)
            if norm:
                return raw, norm
    return "", ""


def _extract_ids(rec: dict[str, Any], id_fields: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for field in id_fields:
        val = normalize_id_value(rec.get(field))
        if val:
            out[field] = val
    return out


def resolve_entities(
    records: Sequence[dict[str, Any]],
    *,
    id_fields: Sequence[str] = DEFAULT_ID_FIELDS,
    name_fields: Sequence[str] = DEFAULT_NAME_FIELDS,
) -> dict[str, Any]:
    """Deterministic, explainable entity resolution with explicit merge & conflict receipts.

    Merges records ONLY on shared exact IDs or shared exact normalized names when
    no conflicting IDs or conflicting normalized names exist. Never performs blind
    fuzzy merges; conflicting pairs are explicitly refused and reported in `conflicts`.
    """
    n = len(records)
    extracted_ids: list[dict[str, str]] = []
    raw_names: list[str] = []
    norm_names: list[str] = []

    for rec in records:
        ids = _extract_ids(rec, id_fields)
        raw_n, norm_n = _extract_primary_name(rec, name_fields)
        extracted_ids.append(ids)
        raw_names.append(raw_n)
        norm_names.append(norm_n)

    id_index: dict[tuple[str, str], list[int]] = defaultdict(list)
    name_index: dict[str, list[int]] = defaultdict(list)

    for idx in range(n):
        for k, v in extracted_ids[idx].items():
            id_index[(k, v)].append(idx)
        if norm_names[idx]:
            name_index[norm_names[idx]].append(idx)

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    members_of: dict[int, list[int]] = {i: [i] for i in range(n)}

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
                members_of[ra].extend(members_of.pop(rb))
            else:
                parent[ra] = rb
                members_of[rb].extend(members_of.pop(ra))

    conflicts: list[dict[str, Any]] = []
    seen_conflict_keys: set[tuple[Any, ...]] = set()
    merge_reasons: dict[tuple[int, int], tuple[str, str]] = {}

    def _pair_conflicts(i: int, j: int, shared_reason: str, shared_val: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        # Check conflicting normalized names when both present
        if norm_names[i] and norm_names[j] and norm_names[i] != norm_names[j]:
            found.append({
                "reason": "conflicting_normalized_name",
                "shared_key": shared_reason,
                "shared_value": shared_val,
                "conflicting_field": "normalized_name",
                "record_indices": [i, j],
                "values": [raw_names[i], raw_names[j]],
                "action": "refused_merge",
            })
        # Check conflicting IDs across all tracked id_fields
        for field in id_fields:
            vi = extracted_ids[i].get(field)
            vj = extracted_ids[j].get(field)
            if vi and vj and vi != vj:
                found.append({
                    "reason": "conflicting_identifier",
                    "shared_key": shared_reason,
                    "shared_value": shared_val,
                    "conflicting_field": field,
                    "record_indices": [i, j],
                    "values": [vi, vj],
                    "action": "refused_merge",
                })
        # Check conflicting phone numbers when both records provide one
        _phone_keys = ("phone", "mobile", "phone_kw", "telephone", "الهاتف", "رقم الهاتف")
        pi_raw = next((str(records[i].get(pk)).strip() for pk in _phone_keys if records[i].get(pk) not in (None, "")), "")
        pj_raw = next((str(records[j].get(pk)).strip() for pk in _phone_keys if records[j].get(pk) not in (None, "")), "")
        if pi_raw and pj_raw:
            pi_norm = re.sub(r"[\s\-\(\)\+]+", "", strip_bidi_controls(pi_raw).translate(DIGITS))
            pj_norm = re.sub(r"[\s\-\(\)\+]+", "", strip_bidi_controls(pj_raw).translate(DIGITS))
            if pi_norm and pj_norm and pi_norm != pj_norm:
                found.append({
                    "reason": "conflicting_phone",
                    "shared_key": shared_reason,
                    "shared_value": shared_val,
                    "conflicting_field": "phone",
                    "record_indices": [i, j],
                    "values": [pi_raw, pj_raw],
                    "action": "refused_merge",
                })
        return found

    def _try_merge(i: int, j: int, reason: str, val: str) -> None:
        ri, rj = find(i), find(j)
        if ri == rj:
            return
        cluster_conflicts: list[dict[str, Any]] = []
        for mi in members_of[ri]:
            for mj in members_of[rj]:
                cluster_conflicts.extend(_pair_conflicts(min(mi, mj), max(mi, mj), reason, val))
        if cluster_conflicts:
            for c in cluster_conflicts:
                ck = (c["reason"], c["shared_key"], c["conflicting_field"], tuple(c["record_indices"]))
                if ck not in seen_conflict_keys:
                    seen_conflict_keys.add(ck)
                    conflicts.append(c)
        else:
            union(i, j)
            merge_reasons.setdefault((min(i, j), max(i, j)), (reason, val))

    # 1. Exact ID matching
    for (field, val), indices in sorted(id_index.items()):
        if len(indices) < 2:
            continue
        reason = f"exact_id:{field}"
        for pos in range(len(indices)):
            for pos2 in range(pos + 1, len(indices)):
                _try_merge(indices[pos], indices[pos2], reason, val)

    # 2. Exact normalized name matching
    for nname, indices in sorted(name_index.items()):
        if len(indices) < 2:
            continue
        reason = "exact_normalized_name"
        for pos in range(len(indices)):
            for pos2 in range(pos + 1, len(indices)):
                _try_merge(indices[pos], indices[pos2], reason, nname)

    clusters: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        clusters[find(idx)].append(idx)

    merged_groups: list[dict[str, Any]] = []
    singletons: list[int] = []
    group_counter = 0

    for root in sorted(clusters):
        members = sorted(clusters[root])
        if len(members) == 1:
            singletons.append(members[0])
            continue
        group_counter += 1
        reasons_used: list[str] = []
        matched_values: list[str] = []
        for pos in range(len(members)):
            for pos2 in range(pos + 1, len(members)):
                pair = (members[pos], members[pos2])
                if pair in merge_reasons:
                    r, mv = merge_reasons[pair]
                    if r not in reasons_used:
                        reasons_used.append(r)
                    if mv not in matched_values:
                        matched_values.append(mv)
        canonical_name = next((raw_names[m] for m in members if raw_names[m]), "")
        merged_groups.append({
            "group_id": f"ENT-{group_counter:03d}",
            "record_indices": members,
            "match_reasons": reasons_used or ["transitive_exact_match"],
            "matched_values": matched_values,
            "canonical_name": canonical_name,
        })

    duplicate_records_grouped = sum(len(g["record_indices"]) - 1 for g in merged_groups)

    return {
        "ok": len(conflicts) == 0,
        "review_required": True,
        "execution_authorized": False,
        "record_count": n,
        "merged_groups": merged_groups,
        "conflicts": conflicts,
        "singletons": singletons,
        "summary": {
            "merged_group_count": len(merged_groups),
            "duplicate_records_grouped": duplicate_records_grouped,
            "conflict_count": len(conflicts),
            "singleton_count": len(singletons),
        },
    }


def _load_rows(rows_or_csv_path: Sequence[dict[str, Any]] | str | Path) -> list[dict[str, Any]]:
    if isinstance(rows_or_csv_path, (str, Path)):
        p = Path(rows_or_csv_path)
        if p.is_symlink() or any(parent.is_symlink() for parent in p.parents):
            raise ValueError(f"Symlink input or parent directory not allowed: {p}")
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            return [dict(row) for row in csv.DictReader(fh)]
    return [dict(r) for r in rows_or_csv_path]


def profile_tabular_dataset(
    rows_or_csv_path: Sequence[dict[str, Any]] | str | Path,
    *,
    key_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Read-only tabular data-quality & contract profiler."""
    rows = _load_rows(rows_or_csv_path)
    row_count = len(rows)
    col_names: list[str] = []
    seen_cols: set[str] = set()
    for r in rows:
        for k in r.keys():
            if k not in seen_cols:
                seen_cols.add(k)
                col_names.append(k)

    columns_profile: dict[str, dict[str, Any]] = {}
    total_formula_risks = 0
    total_arabic_hygiene_issues = 0
    kuwait_id_checks: dict[str, dict[str, int]] = {}
    issues: list[dict[str, Any]] = []

    for col in col_names:
        null_count = 0
        formula_count = 0
        hygiene_count = 0
        distinct_vals: set[str] = set()
        col_lower = col.lower()
        is_civil_id = "civil_id" in col_lower or col_lower == "civilid"
        is_iban = "iban" in col_lower
        valid_id_cnt = 0
        invalid_id_cnt = 0

        for idx, r in enumerate(rows):
            raw = r.get(col)
            s = "" if raw is None else str(raw)
            if not s.strip():
                null_count += 1
                continue
            distinct_vals.add(s.strip())
            if safe_cell(s) != s:
                formula_count += 1
                total_formula_risks += 1
                issues.append({"code": "formula_injection_risk", "column": col, "row": idx})
            hyg = inspect_arabic_hygiene(s)
            if not hyg["clean"]:
                hygiene_count += 1
                total_arabic_hygiene_issues += 1
                issues.append({
                    "code": "arabic_hygiene_issue",
                    "column": col,
                    "row": idx,
                    "details": hyg["issues"],
                })
            if is_civil_id:
                norm_cid = normalize_id_value(s)
                if _valid_civil_id(norm_cid):
                    valid_id_cnt += 1
                else:
                    invalid_id_cnt += 1
                    issues.append({"code": "invalid_kuwait_civil_id", "column": col, "row": idx})
            elif is_iban:
                norm_iban = normalize_id_value(s)
                if _valid_iban(norm_iban):
                    valid_id_cnt += 1
                else:
                    invalid_id_cnt += 1
                    issues.append({"code": "invalid_iban", "column": col, "row": idx})

        columns_profile[col] = {
            "null_count": null_count,
            "null_rate": round((null_count / row_count), 4) if row_count else 0.0,
            "distinct_count": len(distinct_vals),
            "formula_injection_count": formula_count,
            "arabic_hygiene_issue_count": hygiene_count,
        }
        if is_civil_id or is_iban:
            kuwait_id_checks[col] = {
                "valid_count": valid_id_cnt,
                "invalid_count": invalid_id_cnt,
            }

    duplicate_keys: list[dict[str, Any]] = []
    if key_fields:
        key_counter: Counter[tuple[str, ...]] = Counter()
        for r in rows:
            tup = tuple(normalize_id_value(r.get(k)) for k in key_fields)
            if any(tup):
                key_counter[tup] += 1
        for tup, cnt in sorted(key_counter.items()):
            if cnt > 1:
                duplicate_keys.append({"key": list(tup), "count": cnt})
                issues.append({"code": "duplicate_key", "key_fields": list(key_fields), "key": list(tup), "count": cnt})

    return {
        "ok": len(issues) == 0,
        "review_required": True,
        "execution_authorized": False,
        "row_count": row_count,
        "column_count": len(col_names),
        "columns": columns_profile,
        "duplicate_keys": duplicate_keys,
        "kuwait_id_checks": kuwait_id_checks,
        "summary": {
            "formula_injection_cells": total_formula_risks,
            "arabic_hygiene_cells": total_arabic_hygiene_issues,
            "duplicate_key_groups": len(duplicate_keys),
            "issue_count": len(issues),
        },
        "issues": issues,
    }


def compute_dataset_completeness(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute cell-level completeness score and null-bearing column summary (read-only)."""
    if not rows:
        return {"completeness_pct": 100.0, "total_cells": 0, "empty_cells": 0, "columns_with_nulls": []}
    all_cols: List[str] = []
    seen = set()
    for r in rows:
        if isinstance(r, dict):
            for k in r.keys():
                ks = str(k)
                if ks not in seen:
                    seen.add(ks)
                    all_cols.append(ks)
    total_cells = len(rows) * len(all_cols)
    empty_cells = 0
    null_cols: List[str] = []
    for col in all_cols:
        col_empty = 0
        for r in rows:
            val = r.get(col) if isinstance(r, dict) else None
            if val is None or (isinstance(val, str) and not val.strip()):
                col_empty += 1
        empty_cells += col_empty
        if col_empty > 0:
            null_cols.append(col)
    pct = round(((total_cells - empty_cells) / total_cells) * 100.0, 2) if total_cells else 100.0
    return {
        "completeness_pct": pct,
        "total_cells": total_cells,
        "empty_cells": empty_cells,
        "columns_with_nulls": null_cols,
    }


def summarize_duplicate_keys(rows: Sequence[Dict[str, Any]], key_fields: Sequence[str]) -> Dict[str, Any]:
    """Compute exact duplicate-key groups and duplicate rate percentage (read-only)."""
    if not rows or not key_fields:
        return {"duplicate_rate_pct": 0.0, "duplicate_group_count": 0, "duplicate_groups": []}
    buckets: Dict[tuple, List[int]] = {}
    for idx, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            continue
        k = tuple(str(r.get(f, "") or "").strip().lower() for f in key_fields)
        if any(k):
            buckets.setdefault(k, []).append(idx)
    dups = [{"key": list(k), "rows": idxs} for k, idxs in buckets.items() if len(idxs) > 1]
    dup_rows = sum(len(d["rows"]) - 1 for d in dups)
    rate = round((dup_rows / len(rows)) * 100.0, 2) if rows else 0.0
    return {
        "duplicate_rate_pct": rate,
        "duplicate_group_count": len(dups),
        "duplicate_groups": dups,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline deterministic entity resolution & tabular data-quality auditor."
    )
    parser.add_argument("input_path", help="Path to a JSON array/object or CSV file.")
    parser.add_argument(
        "--mode",
        choices=("resolve", "profile", "all"),
        default="all",
        help="Audit mode: resolve, profile, or all.",
    )
    parser.add_argument(
        "--keys",
        nargs="*",
        default=None,
        help="Optional key column names for duplicate key profiling.",
    )
    parser.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = parser.parse_args(argv)
    p = portable_guard.reject_symlink_path(args.input_path)
    if p.suffix.lower() == ".csv":
        rows = _load_rows(p)
    else:
        raw = json.loads(p.read_text(encoding="utf-8"))
        rows = raw["records"] if isinstance(raw, dict) and "records" in raw else raw

    if args.mode == "resolve":
        out: Any = resolve_entities(rows)
    elif args.mode == "profile":
        out = profile_tabular_dataset(rows, key_fields=args.keys)
    else:
        out = {
            "resolve": resolve_entities(rows),
            "profile": profile_tabular_dataset(rows, key_fields=args.keys),
            "completeness": compute_dataset_completeness(rows),
            "review_required": True,
            "execution_authorized": False,
        }
    if args.compact:
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
