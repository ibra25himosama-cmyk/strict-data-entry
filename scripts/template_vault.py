#!/usr/bin/env python3
"""
SmartForms v6.9 — Fast Read-Only Template Vault Resolver (O(1) Local + Direct Drive Index)
Eliminates drive:search_files round-trips for indexed templates in '04 Templates'
and strictly enforces Permanent Read-Only Fetch (no Drive modification/upload).
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SKILL_DIR = Path(__file__).resolve().parent.parent
_INDEX_PATH = _SKILL_DIR / "references" / "templates_vault_index.json"

_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_NON_WORD_RE = re.compile(r"[^\w\u0600-\u06FF]+")
_INDEX_CACHE: Dict[str, Any] = {"mtime_ns": None, "data": None}


def normalize_ar_query(text: str) -> str:
    if not text:
        return ""
    s = text.strip().lower()
    s = _DIACRITICS_RE.sub("", s)
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    s = _NON_WORD_RE.sub(" ", s)
    return " ".join(s.split())


def load_vault_index(index_path: Optional[Path] = None) -> Dict[str, Any]:
    path = index_path or _INDEX_PATH
    st = os.stat(path)
    if index_path is None and _INDEX_CACHE["mtime_ns"] == st.st_mtime_ns and _INDEX_CACHE["data"] is not None:
        return _INDEX_CACHE["data"]
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if index_path is None:
        _INDEX_CACHE["mtime_ns"] = st.st_mtime_ns
        _INDEX_CACHE["data"] = data
    return data


def _score_template(q_norm: str, q_tokens: set, tpl: Dict[str, Any]) -> float:
    title_no_ext = Path(tpl.get("title", "")).stem
    candidates = [tpl.get("key", ""), title_no_ext, tpl.get("title", "")] + list(tpl.get("aliases", []))
    best = 0.0
    for cand in candidates:
        c_norm = normalize_ar_query(cand)
        if not c_norm:
            continue
        if q_norm == c_norm:
            return 100.0
        if q_norm in c_norm or c_norm in q_norm:
            ratio = min(len(q_norm), len(c_norm)) / float(max(len(q_norm), len(c_norm), 1))
            best = max(best, 75.0 + 20.0 * ratio)
        c_tokens = set(c_norm.split())
        if q_tokens and c_tokens:
            overlap = len(q_tokens & c_tokens)
            if overlap > 0:
                score = (overlap / float(len(q_tokens))) * 55.0 + (overlap / float(len(c_tokens))) * 25.0
                best = max(best, score)
    # Slight preference for locally bundled templates on exact tie
    if best > 0 and tpl.get("local_bundled_path"):
        best += 0.5
    return best


def resolve_template(query: str, downloads_dir: Optional[str] = None, top_k: int = 3) -> Dict[str, Any]:
    data = load_vault_index()
    vault = data.get("vault", {})
    templates = data.get("templates", [])
    q_norm = normalize_ar_query(query)
    q_tokens = set(q_norm.split())

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for tpl in templates:
        sc = _score_template(q_norm, q_tokens, tpl)
        if sc >= 35.0:
            scored.append((sc, tpl))
    scored.sort(key=lambda x: x[0], reverse=True)

    if not scored:
        return {
            "ok": True,
            "matched": False,
            "source": "drive_search_fallback",
            "read_only": True,
            "vault_folder_id": vault.get("folder_id"),
            "next_action": f"drive:search_files(query=\"parentId = '{vault.get('folder_id')}' and title contains '{query.strip()}'\", exclude_content_snippets=true)",
            "candidates": [],
        }

    best_score, best_tpl = scored[0]
    local_rel = best_tpl.get("local_bundled_path")
    local_abs = (_SKILL_DIR / local_rel) if local_rel else None

    if local_abs and local_abs.is_file():
        return {
            "ok": True,
            "matched": True,
            "confidence": round(min(best_score, 100.0), 1),
            "source": "local_bundled",
            "read_only": True,
            "key": best_tpl["key"],
            "title": best_tpl["title"],
            "ext": best_tpl["ext"],
            "local_path": str(local_abs),
            "drive_calls_needed": 0,
            "candidates": [
                {"key": t["key"], "title": t["title"], "score": round(min(s, 100.0), 1)}
                for s, t in scored[:top_k]
            ],
        }

    # Check if already downloaded in current session downloads/
    dl_dir = Path(downloads_dir) if downloads_dir else (_SKILL_DIR.parent.parent.parent / "downloads")
    cached_path = dl_dir / best_tpl["title"]
    if cached_path.is_file() and cached_path.stat().st_size > 0:
        return {
            "ok": True,
            "matched": True,
            "confidence": round(min(best_score, 100.0), 1),
            "source": "session_download_cache",
            "read_only": True,
            "key": best_tpl["key"],
            "title": best_tpl["title"],
            "ext": best_tpl["ext"],
            "local_path": str(cached_path),
            "drive_file_id": best_tpl["drive_file_id"],
            "drive_calls_needed": 0,
            "candidates": [
                {"key": t["key"], "title": t["title"], "score": round(min(s, 100.0), 1)}
                for s, t in scored[:top_k]
            ],
        }

    return {
        "ok": True,
        "matched": True,
        "confidence": round(min(best_score, 100.0), 1),
        "source": "drive_vault_direct",
        "read_only": True,
        "allow_modify_drive": False,
        "key": best_tpl["key"],
        "title": best_tpl["title"],
        "ext": best_tpl["ext"],
        "drive_file_id": best_tpl["drive_file_id"],
        "local_filename": best_tpl["title"],
        "drive_calls_needed": 1,
        "next_action": f"drive:download_file_content(file_id='{best_tpl['drive_file_id']}', local_filename='{best_tpl['title']}')",
        "candidates": [
            {"key": t["key"], "title": t["title"], "score": round(min(s, 100.0), 1)}
            for s, t in scored[:top_k]
        ],
    }


def list_templates() -> Dict[str, Any]:
    data = load_vault_index()
    templates = data.get("templates", [])
    local_items = [t["title"] for t in templates if t.get("local_bundled_path")]
    drive_items = [
        {"key": t["key"], "title": t["title"], "ext": t["ext"], "drive_file_id": t["drive_file_id"]}
        for t in templates
        if not t.get("local_bundled_path")
    ]
    return {
        "ok": True,
        "vault_name": data.get("vault", {}).get("name"),
        "read_only": bool(data.get("vault", {}).get("read_only", True)),
        "total_templates": len(templates),
        "local_bundled_count": len(local_items),
        "drive_only_count": len(drive_items),
        "local_bundled": local_items,
        "drive_direct": drive_items,
    }



def compute_sync_plan(drive_files: List[Dict[str, Any]], index_path: Optional[Path] = None) -> Dict[str, Any]:
    """Compare live read-only Drive listing of '04 Templates' against local index and return ONLY new/changed files."""
    data = load_vault_index(index_path=index_path)
    indexed_by_id = {t.get("drive_file_id"): t for t in data.get("templates", []) if t.get("drive_file_id")}
    to_download: List[Dict[str, Any]] = []
    up_to_date = 0

    for df in drive_files:
        fid = df.get("id") or df.get("drive_file_id")
        title = df.get("title") or df.get("name") or ""
        size = int(df.get("fileSize") or df.get("size_bytes") or 0)
        ext = (df.get("fileExtension") or Path(title).suffix.lstrip(".")).lower()
        if not fid or ext not in ("pdf", "docx", "xlsm", "xlsx"):
            continue
        existing = indexed_by_id.get(fid)
        if existing is None:
            to_download.append({"reason": "new_in_drive", "drive_file_id": fid, "title": title, "ext": ext, "size_bytes": size})
        elif size > 0 and existing.get("size_bytes") and int(existing["size_bytes"]) != size:
            to_download.append({"reason": "size_changed", "drive_file_id": fid, "title": title, "ext": ext, "size_bytes": size, "key": existing.get("key")})
        else:
            up_to_date += 1

    return {
        "ok": True,
        "read_only": True,
        "allow_modify_drive": False,
        "up_to_date_count": up_to_date,
        "pending_download_count": len(to_download),
        "to_download": to_download,
    }




def build_vault_entry(
    template_path: str,
    key: Optional[str] = None,
    aliases: Optional[List[str]] = None,
    drive_file_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect a new local/attached government template and produce a ready-to-index vault entry + field map."""
    p = Path(template_path)
    if not p.is_file():
        return {"ok": False, "error": f"ملف القالب غير موجود: {template_path}"}
    ext = p.suffix.lstrip(".").lower()
    if ext not in ("pdf", "docx", "xlsm", "xlsx"):
        return {"ok": False, "error": f"صيغة القالب غير مدعومة: .{ext}"}
    norm_key = key or re.sub(r"[^a-z0-9_]+", "_", p.stem.lower()).strip("_") or "kuwait_gov_template"
    entry: Dict[str, Any] = {
        "key": norm_key,
        "title": p.name,
        "ext": ext,
        "size_bytes": p.stat().st_size,
        "aliases": list(aliases or [p.stem]),
        "read_only": True,
    }
    if drive_file_id:
        entry["drive_file_id"] = drive_file_id
    field_map: Dict[str, Any] = {}
    if ext in ("pdf", "docx"):
        import fill_engine as fe
        field_map = fe.generate_field_map(str(p))
    return {
        "ok": True,
        "read_only": True,
        "allow_modify_drive": False,
        "vault_entry": entry,
        "field_map": field_map,
    }


def _emit(obj: Any, compact: bool = False) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def slim_resolve_result(res: Dict[str, Any]) -> Dict[str, Any]:
    """Return ultra-low-token payload for LLM tool calls (cuts ~75% output tokens)."""
    out: Dict[str, Any] = {
        "ok": res.get("ok", True),
        "src": res.get("source"),
        "ro": True,
    }
    if res.get("matched"):
        out["title"] = res.get("title")
        if res.get("local_path"):
            out["path"] = res["local_path"]
        elif res.get("drive_file_id"):
            out["id"] = res["drive_file_id"]
        out["calls"] = res.get("drive_calls_needed", 0)
    else:
        out["folder"] = res.get("vault_folder_id")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="SmartForms Fast Read-Only Template Vault Resolver")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    parser.add_argument("--slim", action="store_true", help="Emit ultra-low-token response omitting verbose metadata")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_res = sub.add_parser("resolve", help="Resolve Arabic/English template name to local path or direct Drive file_id")
    p_res.add_argument("query", help="Template name or Arabic request")
    p_res.add_argument("--downloads-dir", default=None, help="Optional session downloads directory for cache check")
    p_res.add_argument("--top-k", type=int, default=3)

    sub.add_parser("list", help="List all indexed templates (local bundled + direct Drive vault)")
    p_sync = sub.add_parser("sync-plan", help="Compare live Drive JSON listing against local index (read-only delta)")
    p_sync.add_argument("--drive-json", required=True, help="Path to JSON file containing Drive files list")

    p_new = sub.add_parser("inspect-new", help="Inspect a new local/attached template and generate vault entry + field map")
    p_new.add_argument("--file", required=True, help="Path to local PDF/DOCX/XLSM template")
    p_new.add_argument("--key", default=None)
    p_new.add_argument("--aliases", nargs="*", default=[])
    p_new.add_argument("--drive-file-id", default=None)

    args = parser.parse_args()
    if args.cmd == "inspect-new":
        res = build_vault_entry(args.file, key=args.key, aliases=args.aliases, drive_file_id=args.drive_file_id)
        _emit(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)
    if args.cmd == "resolve":
        res = resolve_template(args.query, downloads_dir=args.downloads_dir, top_k=args.top_k)
        if args.slim:
            res = slim_resolve_result(res)
        _emit(res, compact=args.compact or args.slim)
    elif args.cmd == "sync-plan":
        raw_df = json.loads(Path(args.drive_json).read_text(encoding="utf-8"))
        files_list = raw_df.get("files", raw_df) if isinstance(raw_df, dict) else raw_df
        res = compute_sync_plan(files_list)
        _emit(res, compact=args.compact or args.slim)
    else:
        res = list_templates()
        if args.slim:
            res = {
                "ok": True,
                "ro": res["read_only"],
                "total": res["total_templates"],
                "local": res["local_bundled"],
                "drive": [[x["title"], x["drive_file_id"]] for x in res["drive_direct"]],
            }
        _emit(res, compact=args.compact or args.slim)


if __name__ == "__main__":
    main()
