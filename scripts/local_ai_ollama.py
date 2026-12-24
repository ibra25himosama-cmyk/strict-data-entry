#!/usr/bin/env python3
"""
Local AI (Ollama) helper for strict-data-entry.

Zero external dependencies (uses Python stdlib urllib/json/base64).
Optional PyMuPDF (fitz) is used when rendering PDF pages for VLM/Tesseract OCR.

Subcommands:
  status            Check local Ollama server, installed models, and hardware profiles.
  ocr               Extract verbatim text or schema-bound JSON from an image/PDF via VLM.
  extract           Map raw text into strict JSON matching a schema or field list (no guessing).
  translate         Translate text or JSON fields locally while protecting literal ID/date/IBAN fields.
  arabize           Arabize/localize text or JSON fields into formal Arabic while protecting literals.
  pipeline          Run ocr/read -> extract -> optional translate/arabize -> cross-check -> audit JSON.
  extract-and-fill  Run pipeline -> validate Kuwait Civil ID/IBAN/phone/email -> fill DOCX/XLSX/PDF.
  batch             Process a folder of images/PDFs/text files with SHA-256 resume & summary report.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPTS_DIR.parent
GLOSSARY_DIR = ROOT_DIR / "references" / "glossaries"
DEFAULT_GLOSSARY_KUWAIT = GLOSSARY_DIR / "kuwait_official_ar.json"
GLOSSARY_ALIASES: dict[str, Path] = {
    "kuwait": DEFAULT_GLOSSARY_KUWAIT,
    "kw": DEFAULT_GLOSSARY_KUWAIT,
    "kuwait-official": DEFAULT_GLOSSARY_KUWAIT,
    "moi": GLOSSARY_DIR / "moi_ar.json",
    "pam": GLOSSARY_DIR / "pam_ar.json",
    "moci": GLOSSARY_DIR / "moci_ar.json",
    "accounting": GLOSSARY_DIR / "accounting_ar.json",
}

DEFAULT_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

PROFILES: dict[str, dict[str, str]] = {
    "light": {
        "ocr": "qwen2.5vl:3b",
        "extract": "qwen3:4b",
        "translate": "translategemma:4b",
        "arabize": "qwen3:4b",
        "description": "8 GB VRAM / 16 GB RAM",
    },
    "balanced": {
        "ocr": "qwen2.5vl:7b",
        "extract": "qwen3:8b",
        "translate": "translategemma:4b",
        "arabize": "qwen3:8b",
        "description": "12-16 GB VRAM",
    },
    "high": {
        "ocr": "qwen2.5vl:7b",
        "extract": "qwen2.5-coder:14b",
        "translate": "translategemma:12b",
        "arabize": "hf.co/yasserrmd/Fanar-1-9B-Instruct-gguf",
        "description": "24 GB+ VRAM",
    },
}

DEFAULT_MODELS: dict[str, str] = {
    "ocr": os.environ.get("SDE_OLLAMA_OCR_MODEL", PROFILES["balanced"]["ocr"]),
    "extract": os.environ.get("SDE_OLLAMA_EXTRACT_MODEL", PROFILES["balanced"]["extract"]),
    "translate": os.environ.get("SDE_OLLAMA_TRANSLATE_MODEL", PROFILES["balanced"]["translate"]),
    "arabize": os.environ.get("SDE_OLLAMA_ARABIZE_MODEL", PROFILES["balanced"]["arabize"]),
}

RECOMMENDED_MODELS: dict[str, list[dict[str, str]]] = {
    "ocr": [
        {"tag": "qwen2.5vl:7b", "notes": "Arabic+English scanned forms & tables -> JSON"},
        {"tag": "qwen2.5vl:3b", "notes": "Lighter VLM for 8 GB VRAM"},
    ],
    "extract": [
        {"tag": "qwen3:8b", "notes": "Best balanced local model for Arabic + structured JSON"},
        {"tag": "qwen2.5-coder:7b", "notes": "Very strict JSON schema adherence"},
        {"tag": "qwen2.5-coder:14b", "notes": "Higher accuracy for complex schemas (12-16GB VRAM)"},
    ],
    "translate": [
        {"tag": "translategemma:4b", "notes": "Fast dedicated translation (55 languages incl. Arabic)"},
        {"tag": "translategemma:12b", "notes": "Higher quality translation (12-16GB VRAM)"},
        {"tag": "translategemma:27b", "notes": "Highest quality translation (24GB+ VRAM)"},
    ],
    "arabize": [
        {"tag": "hf.co/yasserrmd/Fanar-1-9B-Instruct-gguf", "notes": "Gulf & formal Arabic phrasing"},
        {"tag": "qwen3:8b", "notes": "Strong multilingual + formal Arabic fallback"},
    ],
}

DEFAULT_PROTECTED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "civil_id",
        "kuwait_civil_id",
        "national_id",
        "iban",
        "account_no",
        "account_number",
        "passport",
        "passport_no",
        "passport_number",
        "mrz",
        "mrz_line1",
        "mrz_line2",
        "phone",
        "mobile",
        "tel",
        "telephone",
        "email",
        "date",
        "dob",
        "birth_date",
        "date_of_birth",
        "issue_date",
        "expiry_date",
        "expiry",
        "amount",
        "total",
        "subtotal",
        "tax",
        "vat",
        "currency",
        "cr_number",
        "license_no",
        "license_number",
        "paci",
        "paci_number",
        "code",
        "reference",
        "ref_no",
        "serial",
        "barcode",
        "qr",
        "qr_code",
    }
)

IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
TEXT_EXTENSIONS: frozenset[str] = frozenset({".txt", ".md", ".csv", ".json"})


def _normalize_key(key: str) -> str:
    return key.strip().lower().replace("-", "_").replace(" ", "_")


def _is_protected_key(key: str, protected: set[str]) -> bool:
    norm = _normalize_key(key)
    if norm in protected:
        return True
    return any(
        norm.endswith(suffix)
        for suffix in ("_id", "_no", "_number", "_iban", "_date", "_mrz", "_email", "_phone", "_code")
    )


def _resolve_model(explicit: str | None, role: str, profile: str | None) -> str:
    if explicit:
        return explicit
    if profile and profile in PROFILES:
        return PROFILES[profile][role]
    return DEFAULT_MODELS[role]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Ollama HTTP {exc.code} from {url}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot connect to Ollama at {url}: {exc.reason}. "
            "Ensure Ollama is running (`ollama serve`)."
        ) from exc


def ollama_list_models(host: str, timeout: int = 10) -> list[str]:
    resp = _http_json(f"{host.rstrip('/')}/api/tags", timeout=timeout)
    models = resp.get("models") or []
    return [str(m.get("name", "")) for m in models if m.get("name")]


def ollama_chat(
    host: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    response_format: dict[str, Any] | str | None = None,
    temperature: float = 0.0,
    timeout: int = 300,
    think: bool | None = None,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if response_format is not None:
        payload["format"] = response_format
    if think is not None:
        payload["think"] = think

    resp = _http_json(f"{host.rstrip('/')}/api/chat", payload=payload, timeout=timeout)
    msg = resp.get("message") or {}
    content = msg.get("content")
    if content is None:
        raise RuntimeError(f"Unexpected Ollama response (missing message.content): {resp}")
    return str(content)


def _strip_code_fences(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def _parse_json_strict(text: str) -> Any:
    cleaned = _strip_code_fences(text)
    return json.loads(cleaned)


def _schema_from_fields(fields_csv: str) -> dict[str, Any]:
    fields = [f.strip() for f in fields_csv.split(",") if f.strip()]
    if not fields:
        raise ValueError("--fields must contain at least one field name.")
    return {
        "type": "object",
        "properties": {f: {"type": ["string", "null"]} for f in fields},
        "required": fields,
        "additionalProperties": False,
    }


def _load_schema(schema_path: str | None, fields_csv: str | None) -> dict[str, Any] | None:
    if schema_path:
        p = Path(schema_path)
        return json.loads(p.read_text(encoding="utf-8"))
    if fields_csv:
        return _schema_from_fields(fields_csv)
    return None


def _load_input_images(path: Path, dpi: int = 200, max_pages: int = 5) -> list[str]:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return [base64.b64encode(path.read_bytes()).decode("ascii")]
    if ext == ".pdf":
        try:
            import fitz  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "PyMuPDF (fitz) is required to render PDF pages for VLM OCR. "
                "Install it with: pip install PyMuPDF"
            ) from exc
        images: list[str] = []
        with fitz.open(str(path)) as doc:
            page_count = min(len(doc), max_pages)
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            for idx in range(page_count):
                pix = doc[idx].get_pixmap(matrix=mat, alpha=False)
                images.append(base64.b64encode(pix.tobytes("png")).decode("ascii"))
        return images
    raise ValueError(f"Unsupported image/PDF format: {path.suffix}")


def _run_tesseract_ocr(path: Path, lang: str = "ara+eng", dpi: int = 200, max_pages: int = 5) -> str:
    if not shutil.which("tesseract"):
        raise RuntimeError(
            "tesseract binary not found on PATH. Install with: "
            "sudo apt-get install -y tesseract-ocr tesseract-ocr-eng tesseract-ocr-ara"
        )
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        proc = subprocess.run(
            ["tesseract", str(path), "stdout", "-l", lang],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"tesseract failed: {proc.stderr.strip()}")
        return proc.stdout
    if ext == ".pdf":
        try:
            import fitz  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("PyMuPDF (fitz) is required for PDF tesseract OCR.") from exc
        import tempfile

        chunks: list[str] = []
        with fitz.open(str(path)) as doc, tempfile.TemporaryDirectory() as tmp:
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            for idx in range(min(len(doc), max_pages)):
                pix = doc[idx].get_pixmap(matrix=mat, alpha=False)
                png_path = Path(tmp) / f"page_{idx + 1}.png"
                pix.save(str(png_path))
                proc = subprocess.run(
                    ["tesseract", str(png_path), "stdout", "-l", lang],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"tesseract failed on page {idx + 1}: {proc.stderr.strip()}")
                chunks.append(proc.stdout)
        return "\n\n".join(chunks)
    raise ValueError(f"Unsupported format for tesseract OCR: {path.suffix}")


def _cross_check_literals(data: Any, reference_text: str, protected: set[str]) -> list[dict[str, str]]:
    """Return mismatches where extracted literal field values do not appear verbatim in reference_text."""
    if not isinstance(data, dict):
        return []
    compact_ref = re.sub(r"\s+", "", reference_text).upper()
    issues: list[dict[str, str]] = []
    for k, v in data.items():
        if not isinstance(v, str) or not v.strip():
            continue
        if not _is_protected_key(k, protected):
            continue
        compact_val = re.sub(r"\s+", "", v).upper()
        if len(compact_val) < 4:
            continue
        if compact_val not in compact_ref:
            issues.append(
                {
                    "field": k,
                    "extracted_value": v,
                    "status": "NOT_FOUND_IN_CROSS_CHECK_TEXT",
                }
            )
    return issues


def validate_extracted_fields(data: Any) -> dict[str, Any]:
    """Deterministically validate recognized Kuwait Civil ID, IBAN, GCC phone, and email fields."""
    if not isinstance(data, dict):
        return {"valid": True, "checked": [], "errors": []}

    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import validate_ids as vid  # type: ignore[import-not-found]

    arabic_digits_trans = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    checked: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for k, v in data.items():
        if not isinstance(v, str) or not v.strip():
            continue
        norm = _normalize_key(k)
        raw_val = v.strip()
        ascii_val = raw_val.translate(arabic_digits_trans)
        has_arabic_digits = ascii_val != raw_val
        result: dict[str, Any] | None = None
        if norm in ("civil_id", "kuwait_civil_id") or norm.endswith("_civil_id"):
            result = vid.validate_kuwait_civil_id(raw_val)
            if has_arabic_digits and not result.get("valid"):
                ascii_check = vid.validate_kuwait_civil_id(ascii_val)
                warnings.append(
                    {
                        "field": k,
                        "code": "ARABIC_INDIC_DIGITS_DETECTED",
                        "raw": raw_val,
                        "ascii_candidate": ascii_val,
                        "ascii_valid": bool(ascii_check.get("valid")),
                    }
                )
        elif norm == "iban" or norm.endswith("_iban"):
            result = vid.validate_iban(raw_val)
        elif norm in ("phone", "mobile", "tel", "telephone") or norm.endswith(("_phone", "_mobile")):
            result = vid.validate_gcc_phone(raw_val)
            if has_arabic_digits and not result.get("valid"):
                ascii_check = vid.validate_gcc_phone(ascii_val)
                warnings.append(
                    {
                        "field": k,
                        "code": "ARABIC_INDIC_DIGITS_DETECTED",
                        "raw": raw_val,
                        "ascii_candidate": ascii_val,
                        "ascii_valid": bool(ascii_check.get("valid")),
                    }
                )
        elif norm == "email" or norm.endswith("_email"):
            result = vid.validate_email(raw_val)

        if result is not None:
            entry = {"field": k, **result}
            checked.append(entry)
            if not result.get("valid", False):
                errors.append(entry)

    return {"valid": len(errors) == 0, "checked": checked, "errors": errors, "warnings": warnings}


def _write_output(text: str, output_path: str | None) -> None:
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        print(text)


def _read_text_arg(file_path: str | None, inline_text: str | None) -> str:
    if file_path:
        return Path(file_path).read_text(encoding="utf-8")
    if inline_text is not None:
        return inline_text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise ValueError("Provide input via --file, --text, or stdin.")


def _parse_protected_keys(extra_csv: str | None) -> set[str]:
    keys = set(DEFAULT_PROTECTED_KEYS)
    if extra_csv:
        for item in extra_csv.split(","):
            norm = _normalize_key(item)
            if norm:
                keys.add(norm)
    return keys


def _load_glossary(path_or_alias: str | None) -> dict[str, str] | None:
    if not path_or_alias:
        return None
    alias_path = GLOSSARY_ALIASES.get(path_or_alias.strip().lower())
    if alias_path is not None:
        return json.loads(alias_path.read_text(encoding="utf-8"))
    return json.loads(Path(path_or_alias).read_text(encoding="utf-8"))


def _transform_json_values(
    obj: Any,
    transform_fn: Any,
    protected: set[str],
    localize_keys: set[str] | None = None,
    current_key: str | None = None,
) -> tuple[Any, list[str], list[str]]:
    """Transform string values recursively while protecting literal keys."""
    transformed_keys: list[str] = []
    skipped_keys: list[str] = []

    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            norm_k = _normalize_key(k)
            if localize_keys is not None and isinstance(v, str):
                if norm_k in localize_keys and not _is_protected_key(k, protected):
                    out[k] = transform_fn(v)
                    transformed_keys.append(k)
                else:
                    out[k] = v
                    skipped_keys.append(k)
            elif isinstance(v, str) and _is_protected_key(k, protected):
                out[k] = v
                skipped_keys.append(k)
            else:
                new_v, t_k, s_k = _transform_json_values(v, transform_fn, protected, localize_keys, k)
                out[k] = new_v
                transformed_keys.extend(t_k)
                skipped_keys.extend(s_k)
        return out, transformed_keys, skipped_keys

    if isinstance(obj, list):
        out_list = []
        for item in obj:
            new_item, t_k, s_k = _transform_json_values(item, transform_fn, protected, localize_keys, current_key)
            out_list.append(new_item)
            transformed_keys.extend(t_k)
            skipped_keys.extend(s_k)
        return out_list, transformed_keys, skipped_keys

    if isinstance(obj, str):
        if current_key and _is_protected_key(current_key, protected):
            return obj, transformed_keys, skipped_keys
        if localize_keys is not None:
            return obj, transformed_keys, skipped_keys
        if not obj.strip():
            return obj, transformed_keys, skipped_keys
        transformed_keys.append(current_key or "$")
        return transform_fn(obj), transformed_keys, skipped_keys

    return obj, transformed_keys, skipped_keys


def cmd_status(args: argparse.Namespace) -> int:
    defaults = {r: _resolve_model(None, r, args.profile) for r in ("ocr", "extract", "translate", "arabize")}
    report: dict[str, Any] = {
        "host": args.host,
        "reachable": False,
        "installed_models": [],
        "active_profile": args.profile or "balanced",
        "profiles": PROFILES,
        "defaults": defaults,
        "missing_models": [],
        "pull_commands": [],
        "kuwait_glossary_available": DEFAULT_GLOSSARY_KUWAIT.exists(),
        "tesseract_available": bool(shutil.which("tesseract")),
        "recommended": RECOMMENDED_MODELS,
    }
    try:
        models = ollama_list_models(args.host, timeout=args.timeout)
        report["reachable"] = True
        report["installed_models"] = models
        installed_set = set(models)
        missing = sorted({m for m in defaults.values() if m not in installed_set})
        report["missing_models"] = missing
        report["pull_commands"] = [f"ollama pull {m}" for m in missing]
    except RuntimeError as exc:
        report["error"] = str(exc)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["reachable"] else 1

    print(f"Ollama host: {report['host']}")
    if report["reachable"]:
        print(f"Status: ONLINE ({len(report['installed_models'])} models installed)")
        for m in report["installed_models"]:
            print(f"  - {m}")
        if report["missing_models"]:
            print(f"\nMissing for profile '{report['active_profile']}':")
            for cmd in report["pull_commands"]:
                print(f"  {cmd}")
        else:
            print(f"\nAll models ready for profile '{report['active_profile']}'.")
    else:
        print(f"Status: OFFLINE ({report.get('error', '')})")
    print(f"Tesseract fallback: {'AVAILABLE' if report['tesseract_available'] else 'NOT FOUND'}")
    print(f"Kuwait glossary: {'AVAILABLE' if report['kuwait_glossary_available'] else 'MISSING'}")
    print("\nHardware profiles (--profile):")
    for name, cfg in PROFILES.items():
        print(f"  {name:<10} ({cfg['description']}): ocr={cfg['ocr']}, extract={cfg['extract']}, translate={cfg['translate']}")
    return 0 if report["reachable"] else 1


def run_ocr(
    host: str,
    model: str,
    input_path: Path,
    *,
    schema: dict[str, Any] | None = None,
    lang: str = "ara+eng",
    dpi: int = 200,
    max_pages: int = 5,
    timeout: int = 300,
    fallback_tesseract: bool = False,
) -> tuple[str, str]:
    """Return (ocr_text, engine_used)."""
    try:
        images_b64 = _load_input_images(input_path, dpi=dpi, max_pages=max_pages)
        if schema is not None:
            prompt = (
                f"Extract data verbatim from this document image (languages: {lang}). "
                "Do NOT guess, invent, or autocorrect unclear values. "
                "Return null for any missing or unreadable field. "
                "Output ONLY valid JSON matching the requested schema."
            )
        else:
            prompt = (
                f"Transcribe all text and tables verbatim from this document image (languages: {lang}). "
                "Preserve original Arabic and English wording, numbers, IDs, dates, and table structure in Markdown. "
                "Do NOT summarize, translate, or guess unreadable characters."
            )
        messages = [{"role": "user", "content": prompt, "images": images_b64}]
        text = ollama_chat(
            host,
            model,
            messages,
            response_format=schema if schema is not None else None,
            temperature=0.0,
            timeout=timeout,
        )
        return text, f"ollama:{model}"
    except Exception:
        if not fallback_tesseract:
            raise
        text = _run_tesseract_ocr(input_path, lang=lang, dpi=dpi, max_pages=max_pages)
        return text, f"tesseract:{lang}"


def cmd_ocr(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"File not found: {input_path}", file=sys.stderr)
        return 1
    schema = _load_schema(args.schema, args.fields)
    model = _resolve_model(args.model, "ocr", args.profile)
    raw, engine = run_ocr(
        args.host,
        model,
        input_path,
        schema=schema,
        lang=args.lang,
        dpi=args.dpi,
        max_pages=args.max_pages,
        timeout=args.timeout,
        fallback_tesseract=args.fallback_tesseract,
    )
    if schema is not None and engine.startswith("ollama:"):
        parsed = _parse_json_strict(raw)
        output = json.dumps(parsed, ensure_ascii=False, indent=2)
    else:
        output = raw
    _write_output(output, args.output)
    return 0


def run_extract(
    host: str,
    model: str,
    text: str,
    *,
    schema: dict[str, Any] | None = None,
    timeout: int = 300,
) -> Any:
    system_prompt = (
        "You are a strict data-entry extraction engine. "
        "Extract values verbatim from the source text. "
        "NEVER guess, invent, translate, or reformat official IDs, names, dates, IBANs, or amounts. "
        "If a field is missing or ambiguous, output null. "
        "Return ONLY valid JSON."
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"Source text:\n\n{text}"},
    ]
    raw = ollama_chat(
        host,
        model,
        messages,
        response_format=schema if schema is not None else "json",
        temperature=0.0,
        timeout=timeout,
        think=False if "qwen3" in model.lower() else None,
    )
    return _parse_json_strict(raw)


def cmd_extract(args: argparse.Namespace) -> int:
    text = _read_text_arg(args.file, args.text)
    schema = _load_schema(args.schema, args.fields)
    model = _resolve_model(args.model, "extract", args.profile)
    data = run_extract(args.host, model, text, schema=schema, timeout=args.timeout)
    _write_output(json.dumps(data, ensure_ascii=False, indent=2), args.output)
    return 0


def run_translate_text(
    host: str,
    model: str,
    text: str,
    *,
    source_lang: str = "en",
    target_lang: str = "ar",
    timeout: int = 300,
) -> str:
    if not text.strip():
        return text
    system_prompt = (
        f"You are a professional translator. Translate strictly from {source_lang} to {target_lang}. "
        "Preserve numbers, dates, codes, acronyms, and proper nouns verbatim. "
        "Output ONLY the translated text with no explanations or notes."
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": text},
    ]
    return ollama_chat(
        host,
        model,
        messages,
        temperature=0.0,
        timeout=timeout,
        think=False if "qwen3" in model.lower() else None,
    ).strip()


def run_arabize_text(
    host: str,
    model: str,
    text: str,
    *,
    glossary: dict[str, str] | None = None,
    register: str = "formal",
    timeout: int = 300,
) -> str:
    if not text.strip():
        return text
    glossary_block = ""
    if glossary:
        pairs = "\n".join(f"- {k} => {v}" for k, v in glossary.items())
        glossary_block = f"\nUse this mandatory terminology glossary:\n{pairs}\n"
    system_prompt = (
        f"You are an expert Arabic localization specialist ({register} administrative/government register). "
        "Arabize and localize the given text into clear, natural, accurate Modern Standard Arabic suitable for official forms. "
        "Preserve all numbers, IDs, dates, codes, IBANs, emails, and currencies verbatim. "
        f"{glossary_block}"
        "Output ONLY the finalized Arabic text with no commentary."
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": text},
    ]
    return ollama_chat(
        host,
        model,
        messages,
        temperature=0.0,
        timeout=timeout,
        think=False if "qwen3" in model.lower() else None,
    ).strip()


def cmd_translate(args: argparse.Namespace) -> int:
    raw = _read_text_arg(args.file, args.text)
    model = _resolve_model(args.model, "translate", args.profile)
    if args.json:
        obj = json.loads(raw)
        protected = _parse_protected_keys(args.protect_keys)
        localize = {_normalize_key(k) for k in args.only_keys.split(",") if k.strip()} if args.only_keys else None
        result, _, _ = _transform_json_values(
            obj,
            lambda s: run_translate_text(
                args.host,
                model,
                s,
                source_lang=args.source_lang,
                target_lang=args.target_lang,
                timeout=args.timeout,
            ),
            protected,
            localize_keys=localize,
        )
        _write_output(json.dumps(result, ensure_ascii=False, indent=2), args.output)
    else:
        translated = run_translate_text(
            args.host,
            model,
            raw,
            source_lang=args.source_lang,
            target_lang=args.target_lang,
            timeout=args.timeout,
        )
        _write_output(translated, args.output)
    return 0


def cmd_arabize(args: argparse.Namespace) -> int:
    raw = _read_text_arg(args.file, args.text)
    glossary = _load_glossary(args.glossary)
    model = _resolve_model(args.model, "arabize", args.profile)
    if args.json:
        obj = json.loads(raw)
        protected = _parse_protected_keys(args.protect_keys)
        localize = {_normalize_key(k) for k in args.only_keys.split(",") if k.strip()} if args.only_keys else None
        result, _, _ = _transform_json_values(
            obj,
            lambda s: run_arabize_text(
                args.host,
                model,
                s,
                glossary=glossary,
                register=args.register,
                timeout=args.timeout,
            ),
            protected,
            localize_keys=localize,
        )
        _write_output(json.dumps(result, ensure_ascii=False, indent=2), args.output)
    else:
        localized = run_arabize_text(
            args.host,
            model,
            raw,
            glossary=glossary,
            register=args.register,
            timeout=args.timeout,
        )
        _write_output(localized, args.output)
    return 0


def run_pipeline_for_file(
    input_path: Path,
    *,
    host: str,
    profile: str | None,
    ocr_model: str | None,
    extract_model: str | None,
    translate_model: str | None,
    arabize_model: str | None,
    lang: str,
    schema: dict[str, Any] | None,
    source_lang: str,
    translate_to: str | None,
    arabize: bool,
    register: str,
    glossary: dict[str, str] | None,
    localize_keys: set[str] | None,
    protected: set[str],
    dpi: int,
    max_pages: int,
    timeout: int,
    fallback_tesseract: bool = False,
    cross_check: bool = False,
    validate_ids_flag: bool = True,
) -> tuple[Any, dict[str, Any]]:
    ext = input_path.suffix.lower()
    source_sha = _sha256_file(input_path)
    eff_ocr = _resolve_model(ocr_model, "ocr", profile)
    eff_extract = _resolve_model(extract_model, "extract", profile)
    eff_translate = _resolve_model(translate_model, "translate", profile)
    eff_arabize = _resolve_model(arabize_model, "arabize", profile)

    steps: list[dict[str, Any]] = []
    if ext in IMAGE_EXTENSIONS or ext == ".pdf":
        raw_text, engine = run_ocr(
            host,
            eff_ocr,
            input_path,
            schema=None,
            lang=lang,
            dpi=dpi,
            max_pages=max_pages,
            timeout=timeout,
            fallback_tesseract=fallback_tesseract,
        )
        steps.append({"step": "ocr", "engine": engine, "chars": len(raw_text)})
    else:
        raw_text = input_path.read_text(encoding="utf-8")
        steps.append({"step": "read_text", "chars": len(raw_text)})

    data = run_extract(host, eff_extract, raw_text, schema=schema, timeout=timeout)
    steps.append({"step": "extract", "model": eff_extract})

    cross_check_issues: list[dict[str, str]] = []
    if cross_check:
        ref_text = raw_text
        if (ext in IMAGE_EXTENSIONS or ext == ".pdf") and shutil.which("tesseract"):
            ref_text = _run_tesseract_ocr(input_path, lang=lang, dpi=dpi, max_pages=max_pages)
        cross_check_issues = _cross_check_literals(data, ref_text, protected)
        steps.append({"step": "cross_check", "mismatches": len(cross_check_issues)})

    if translate_to:
        data, transformed_k, skipped_k = _transform_json_values(
            data,
            lambda s: run_translate_text(
                host,
                eff_translate,
                s,
                source_lang=source_lang,
                target_lang=translate_to,
                timeout=timeout,
            ),
            protected,
            localize_keys=localize_keys,
        )
        steps.append(
            {
                "step": "translate",
                "model": eff_translate,
                "target_lang": translate_to,
                "transformed_keys": transformed_k,
                "protected_skipped_keys": skipped_k,
            }
        )

    if arabize:
        data, transformed_k, skipped_k = _transform_json_values(
            data,
            lambda s: run_arabize_text(
                host,
                eff_arabize,
                s,
                glossary=glossary,
                register=register,
                timeout=timeout,
            ),
            protected,
            localize_keys=localize_keys,
        )
        steps.append(
            {
                "step": "arabize",
                "model": eff_arabize,
                "transformed_keys": transformed_k,
                "protected_skipped_keys": skipped_k,
            }
        )

    validation = validate_extracted_fields(data) if validate_ids_flag else {"valid": True, "checked": [], "errors": []}
    output_json = json.dumps(data, ensure_ascii=False, indent=2)
    audit: dict[str, Any] = {
        "source_file": str(input_path),
        "source_sha256": source_sha,
        "output_sha256": _sha256_bytes(output_json.encode("utf-8")),
        "host": host,
        "profile": profile,
        "steps": steps,
        "cross_check_issues": cross_check_issues,
        "validation": validation,
    }
    return data, audit


def cmd_pipeline(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"File not found: {input_path}", file=sys.stderr)
        return 1

    schema = _load_schema(args.schema, args.fields)
    protected = _parse_protected_keys(args.protect_keys)
    localize = {_normalize_key(k) for k in args.localize_keys.split(",") if k.strip()} if args.localize_keys else None
    glossary = _load_glossary(args.glossary) if args.arabize else None

    data, audit = run_pipeline_for_file(
        input_path,
        host=args.host,
        profile=args.profile,
        ocr_model=args.ocr_model,
        extract_model=args.extract_model,
        translate_model=args.translate_model,
        arabize_model=args.arabize_model,
        lang=args.lang,
        schema=schema,
        source_lang=args.source_lang,
        translate_to=args.translate_to,
        arabize=args.arabize,
        register=args.register,
        glossary=glossary,
        localize_keys=localize,
        protected=protected,
        dpi=args.dpi,
        max_pages=args.max_pages,
        timeout=args.timeout,
        fallback_tesseract=args.fallback_tesseract,
        cross_check=args.cross_check,
        validate_ids_flag=args.validate_ids,
    )

    output_json = json.dumps(data, ensure_ascii=False, indent=2)
    _write_output(output_json, args.output)
    if args.audit_file:
        audit_path = Path(args.audit_file)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    elif args.output:
        audit_path = Path(f"{args.output}.audit.json")
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.validate_ids and not audit["validation"]["valid"]:
        print(
            f"Validation failed: {json.dumps(audit['validation']['errors'], ensure_ascii=False)}",
            file=sys.stderr,
        )
        return 2
    return 0


def cmd_extract_and_fill(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    template_path = Path(args.template)
    output_path = Path(args.output)
    if not input_path.exists():
        print(f"Input not found: {input_path}", file=sys.stderr)
        return 1
    if not template_path.exists():
        print(f"Template not found: {template_path}", file=sys.stderr)
        return 1

    schema = _load_schema(args.schema, args.fields)
    protected = _parse_protected_keys(args.protect_keys)
    localize = {_normalize_key(k) for k in args.localize_keys.split(",") if k.strip()} if args.localize_keys else None
    glossary = _load_glossary(args.glossary) if args.arabize else None

    data, audit = run_pipeline_for_file(
        input_path,
        host=args.host,
        profile=args.profile,
        ocr_model=args.ocr_model,
        extract_model=args.extract_model,
        translate_model=args.translate_model,
        arabize_model=args.arabize_model,
        lang=args.lang,
        schema=schema,
        source_lang=args.source_lang,
        translate_to=args.translate_to,
        arabize=args.arabize,
        register=args.register,
        glossary=glossary,
        localize_keys=localize,
        protected=protected,
        dpi=args.dpi,
        max_pages=args.max_pages,
        timeout=args.timeout,
        fallback_tesseract=args.fallback_tesseract,
        cross_check=args.cross_check,
        validate_ids_flag=True,
    )

    data_json_path = Path(args.data_out) if args.data_out else output_path.with_suffix(".data.json")
    data_json_path.parent.mkdir(parents=True, exist_ok=True)
    data_json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    audit_path = Path(f"{data_json_path}.audit.json")
    if not audit["validation"]["valid"]:
        audit["fill_status"] = "BLOCKED_BY_VALIDATION"
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            "Fill aborted: ID validation failed. Errors: "
            + json.dumps(audit["validation"]["errors"], ensure_ascii=False),
            file=sys.stderr,
        )
        return 2

    if args.cross_check and audit["cross_check_issues"]:
        audit["fill_status"] = "BLOCKED_BY_CROSS_CHECK"
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            "Fill aborted: cross-check mismatch detected: "
            + json.dumps(audit["cross_check_issues"], ensure_ascii=False),
            file=sys.stderr,
        )
        return 3

    ext = template_path.suffix.lower()
    if ext == ".pdf":
        cmd = [
            sys.executable,
            "-B",
            str(SCRIPTS_DIR / "smart_fill_pdf.py"),
            "fill",
            str(template_path),
            str(data_json_path),
            str(output_path),
            "--strict",
        ]
    elif ext in (".docx", ".xlsx"):
        cmd = [
            sys.executable,
            "-B",
            str(SCRIPTS_DIR / "fill_template.py"),
            str(template_path),
            str(data_json_path),
            str(output_path),
            "--strict",
        ]
    else:
        print(f"Unsupported template format: {template_path.suffix} (use .docx, .xlsx, or .pdf)", file=sys.stderr)
        return 1

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    audit["fill_status"] = "FILLED" if proc.returncode == 0 else f"FILL_FAILED_RC_{proc.returncode}"
    audit["filled_output"] = str(output_path)
    audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    if proc.returncode != 0:
        print(proc.stderr or proc.stdout, file=sys.stderr)
        return proc.returncode
    return 0


def _export_batch_csv(rows: list[dict[str, Any]], out_path: Path) -> None:
    import csv

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = ["_source_file", "_status", "_cross_check_mismatches", "_validation_errors"]
    for row in rows:
        for k in row.keys():
            if k not in fieldnames:
                fieldnames.append(k)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _export_batch_xlsx(rows: list[dict[str, Any]], out_path: Path) -> bool:
    """Export batch rows to Excel (.xlsx) with '@' text format on all cells to preserve leading zeros."""
    try:
        import openpyxl  # type: ignore[import-not-found]
    except ImportError:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = ["_source_file", "_status", "_cross_check_mismatches", "_validation_errors"]
    for row in rows:
        for k in row.keys():
            if k not in fieldnames:
                fieldnames.append(k)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extracted"
    ws.append(fieldnames)
    for row in rows:
        values = ["" if row.get(k) is None else str(row.get(k)) for k in fieldnames]
        ws.append(values)
        r_idx = ws.max_row
        for c_idx in range(1, len(fieldnames) + 1):
            ws.cell(row=r_idx, column=c_idx).number_format = "@"
    wb.save(str(out_path))
    return True


def cmd_batch(args: argparse.Namespace) -> int:
    in_dir = Path(args.input_dir)
    out_dir = Path(args.output_dir)
    if not in_dir.is_dir():
        print(f"Input directory not found: {in_dir}", file=sys.stderr)
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)

    schema = _load_schema(args.schema, args.fields)
    protected = _parse_protected_keys(args.protect_keys)
    localize = {_normalize_key(k) for k in args.localize_keys.split(",") if k.strip()} if args.localize_keys else None
    glossary = _load_glossary(args.glossary) if args.arabize else None

    supported = IMAGE_EXTENSIONS | TEXT_EXTENSIONS | {".pdf"}
    files = sorted(p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() in supported)

    summary_items: list[dict[str, Any]] = []
    export_rows: list[dict[str, Any]] = []
    for path in files:
        out_json = out_dir / f"{path.stem}.json"
        audit_json = out_dir / f"{path.stem}.json.audit.json"
        src_sha = _sha256_file(path)

        if args.resume and out_json.exists() and audit_json.exists():
            try:
                prev_audit = json.loads(audit_json.read_text(encoding="utf-8"))
                if prev_audit.get("source_sha256") == src_sha:
                    summary_items.append({"file": path.name, "status": "SKIPPED_UNCHANGED", "output": str(out_json)})
                    prev_data = json.loads(out_json.read_text(encoding="utf-8"))
                    if isinstance(prev_data, dict):
                        export_rows.append(
                            {
                                **prev_data,
                                "_source_file": path.name,
                                "_status": "SKIPPED_UNCHANGED",
                                "_cross_check_mismatches": len(prev_audit.get("cross_check_issues") or []),
                                "_validation_errors": len((prev_audit.get("validation") or {}).get("errors") or []),
                            }
                        )
                    continue
            except Exception:
                pass

        try:
            data, audit = run_pipeline_for_file(
                path,
                host=args.host,
                profile=args.profile,
                ocr_model=args.ocr_model,
                extract_model=args.extract_model,
                translate_model=args.translate_model,
                arabize_model=args.arabize_model,
                lang=args.lang,
                schema=schema,
                source_lang=args.source_lang,
                translate_to=args.translate_to,
                arabize=args.arabize,
                register=args.register,
                glossary=glossary,
                localize_keys=localize,
                protected=protected,
                dpi=args.dpi,
                max_pages=args.max_pages,
                timeout=args.timeout,
                fallback_tesseract=args.fallback_tesseract,
                cross_check=args.cross_check,
                validate_ids_flag=args.validate_ids,
            )
            out_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            audit_json.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
            status = "OK" if audit["validation"]["valid"] else "VALIDATION_ERROR"
            summary_items.append(
                {
                    "file": path.name,
                    "status": status,
                    "output": str(out_json),
                    "cross_check_mismatches": len(audit["cross_check_issues"]),
                }
            )
            if isinstance(data, dict):
                export_rows.append(
                    {
                        **data,
                        "_source_file": path.name,
                        "_status": status,
                        "_cross_check_mismatches": len(audit["cross_check_issues"]),
                        "_validation_errors": len(audit["validation"]["errors"]),
                    }
                )
        except Exception as exc:
            summary_items.append({"file": path.name, "status": "ERROR", "error": str(exc)})
            export_rows.append(
                {
                    "_source_file": path.name,
                    "_status": "ERROR",
                    "_cross_check_mismatches": 0,
                    "_validation_errors": str(exc),
                }
            )

    exports: dict[str, str] = {}
    if args.export_csv:
        csv_path = Path(args.export_csv)
        _export_batch_csv(export_rows, csv_path)
        exports["csv"] = str(csv_path)
    if args.export_xlsx:
        xlsx_path = Path(args.export_xlsx)
        if _export_batch_xlsx(export_rows, xlsx_path):
            exports["xlsx"] = str(xlsx_path)
        else:
            fallback_csv = xlsx_path.with_suffix(".csv")
            _export_batch_csv(export_rows, fallback_csv)
            exports["csv_fallback"] = str(fallback_csv)

    summary = {
        "total": len(files),
        "ok": sum(1 for i in summary_items if i["status"] == "OK"),
        "skipped": sum(1 for i in summary_items if i["status"] == "SKIPPED_UNCHANGED"),
        "errors": sum(1 for i in summary_items if i["status"] in ("ERROR", "VALIDATION_ERROR")),
        "exports": exports,
        "items": summary_items,
    }
    summary_path = out_dir / "batch_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["errors"] == 0 else 2


def cmd_review_html(args: argparse.Namespace) -> int:
    """Generate a self-contained RTL Arabic HTML review page from a batch output directory."""
    import html as html_lib

    batch_dir = Path(args.batch_dir)
    if not batch_dir.is_dir():
        print(f"Batch directory not found: {batch_dir}", file=sys.stderr)
        return 1
    out_html = Path(args.output) if args.output else batch_dir / "review.html"

    records: list[dict[str, Any]] = []
    for audit_path in sorted(batch_dir.glob("*.json.audit.json")):
        json_path = Path(str(audit_path).removesuffix(".audit.json"))
        if not json_path.exists():
            continue
        try:
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        val = audit.get("validation") or {}
        val_errors = val.get("errors") or []
        val_warnings = val.get("warnings") or []
        cross_issues = audit.get("cross_check_issues") or []
        has_issues = bool(val_errors or val_warnings or cross_issues)
        if not args.all and not has_issues:
            continue
        records.append(
            {
                "file": Path(str(audit.get("source_file", json_path.name))).name,
                "json_file": json_path.name,
                "data": data if isinstance(data, dict) else {"value": data},
                "errors": val_errors,
                "warnings": val_warnings,
                "cross_check_issues": cross_issues,
            }
        )

    embedded_json = json.dumps(records, ensure_ascii=False).replace("</", "<\\/")
    title_text = html_lib.escape("بوابة مراجعة البيانات المحلية — strict-data-entry")
    page = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_text}</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;background:#f4f6f9;color:#111827;margin:0;padding:24px}}
h1{{margin:0 0 8px;font-size:22px}}
.bar{{display:flex;gap:12px;align-items:center;margin-bottom:20px;flex-wrap:wrap}}
button{{background:#0f766e;color:#fff;border:0;padding:10px 16px;border-radius:8px;cursor:pointer;font-size:14px}}
button:hover{{background:#115e59}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;margin-bottom:16px;box-shadow:0 1px 2px rgba(0,0,0,.04)}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;margin-inline-start:6px}}
.err{{background:#fee2e2;color:#991b1b}}
.warn{{background:#fef3c7;color:#92400e}}
.ok{{background:#dcfce7;color:#166534}}
table{{width:100%;border-collapse:collapse;margin-top:10px}}
th,td{{border-bottom:1px solid #e5e7eb;padding:8px;text-align:right;font-size:14px}}
input{{width:100%;padding:6px 8px;border:1px solid #d1d5db;border-radius:6px;font-family:monospace;direction:ltr;text-align:left}}
.notes{{font-size:12px;color:#6b7280;margin-top:8px}}
</style>
</head>
<body>
<h1>{title_text}</h1>
<div class="bar">
  <span id="summary"></span>
  <button type="button" onclick="exportCorrected()">تصدير JSON المصحّح</button>
</div>
<div id="container"></div>
<script>
const RECORDS = {embedded_json};
function render() {{
  document.getElementById('summary').textContent = `السجلات المعروضة: ${{RECORDS.length}}`;
  const root = document.getElementById('container');
  root.innerHTML = '';
  if (!RECORDS.length) {{
    root.innerHTML = '<div class="card"><span class="badge ok">لا توجد أخطاء أو تحذيرات للمراجعة</span></div>';
    return;
  }}
  RECORDS.forEach((rec, idx) => {{
    const card = document.createElement('div');
    card.className = 'card';
    const badges = [];
    if (rec.errors.length) badges.push(`<span class="badge err">أخطاء تحقق: ${{rec.errors.length}}</span>`);
    if (rec.cross_check_issues.length) badges.push(`<span class="badge err">اختلاف مطابقة: ${{rec.cross_check_issues.length}}</span>`);
    if (rec.warnings.length) badges.push(`<span class="badge warn">تحذيرات: ${{rec.warnings.length}}</span>`);
    if (!badges.length) badges.push('<span class="badge ok">سليم</span>');
    let rows = '';
    for (const [k, v] of Object.entries(rec.data)) {{
      const safeVal = (v === null || v === undefined) ? '' : String(v).replace(/"/g, '&quot;');
      rows += `<tr><th>${{k}}</th><td><input data-idx="${{idx}}" data-key="${{k}}" value="${{safeVal}}"></td></tr>`;
    }}
    const notes = [...rec.errors.map(e => `خطأ [${{e.field}}]: ${{(e.flags||[]).join(' | ')}}`),
                   ...rec.warnings.map(w => `تحذير [${{w.field}}]: ${{w.code}} (مقترح: ${{w.ascii_candidate||''}})`),
                   ...rec.cross_check_issues.map(c => `مطابقة [${{c.field}}]: ${{c.status}}`)];
    card.innerHTML = `<strong>${{rec.file}}</strong> ${{badges.join('')}}<table>${{rows}}</table>` +
      (notes.length ? `<div class="notes">${{notes.join('<br>')}}</div>` : '');
    root.appendChild(card);
  }});
}}
function exportCorrected() {{
  document.querySelectorAll('input[data-idx]').forEach(inp => {{
    const i = Number(inp.dataset.idx);
    RECORDS[i].data[inp.dataset.key] = inp.value === '' ? null : inp.value;
  }});
  const out = RECORDS.map(r => ({{ file: r.file, json_file: r.json_file, data: r.data }}));
  const blob = new Blob([JSON.stringify(out, null, 2)], {{ type: 'application/json;charset=utf-8' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'reviewed_corrected.json';
  a.click();
}}
render();
</script>
</body>
</html>
"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(page, encoding="utf-8")
    print(json.dumps({"output": str(out_html), "records_included": len(records)}, ensure_ascii=False))
    return 0


def cmd_setup_script(args: argparse.Namespace) -> int:
    """Generate a ready-to-run shell/PowerShell setup script for the selected hardware profile."""
    profile = args.profile or "balanced"
    cfg = PROFILES[profile]
    models = sorted({cfg["ocr"], cfg["extract"], cfg["translate"], cfg["arabize"]})
    fmt = args.format
    if fmt == "ps1":
        lines = [
            f"# strict-data-entry local AI setup (profile: {profile} — {cfg['description']})",
            "if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {",
            "  Write-Host 'Install Ollama from https://ollama.com/download' -ForegroundColor Yellow",
            "  exit 1",
            "}",
            *[f"ollama pull {m}" for m in models],
            "python -m pip install --upgrade PyMuPDF openpyxl python-docx Pillow",
            "Write-Host 'Done! Verify with: python scripts/strict_entry.py local-ai --profile "
            + profile
            + " status' -ForegroundColor Green",
        ]
    else:
        lines = [
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            f"# strict-data-entry local AI setup (profile: {profile} — {cfg['description']})",
            "if ! command -v ollama >/dev/null 2>&1; then",
            "  echo 'Install Ollama from https://ollama.com/download' >&2",
            "  exit 1",
            "fi",
            *[f"ollama pull {m}" for m in models],
            "python3 -m pip install --upgrade PyMuPDF openpyxl python-docx Pillow",
            "command -v tesseract >/dev/null 2>&1 || echo 'Optional CPU fallback: sudo apt-get install -y tesseract-ocr tesseract-ocr-eng tesseract-ocr-ara'",
            f"echo 'Done! Verify with: python3 scripts/strict_entry.py local-ai --profile {profile} status'",
        ]
    script_text = "\n".join(lines) + "\n"
    _write_output(script_text, args.output)
    return 0


def cmd_prepare_dataset(args: argparse.Namespace) -> int:
    """Build validated train.jsonl and val.jsonl chat datasets from source texts + verified JSON labels."""
    import random

    source_dir = Path(args.source_dir)
    labels_path = Path(args.labels)
    out_dir = Path(args.output_dir)
    if not source_dir.is_dir():
        print(f"Source directory not found: {source_dir}", file=sys.stderr)
        return 1
    if not labels_path.exists():
        print(f"Labels path not found: {labels_path}", file=sys.stderr)
        return 1

    system_prompt = args.system_prompt or (
        "You are a strict data-entry extraction engine for official Kuwaiti forms. "
        "Extract values verbatim as valid JSON. Return null for any missing or unclear value. "
        "NEVER alter Civil ID, passport number, MRZ, IBAN, phone, email, date, or amount."
    )

    label_pairs: list[tuple[str, dict[str, Any]]] = []
    if labels_path.is_file():
        raw_labels = json.loads(labels_path.read_text(encoding="utf-8"))
        if not isinstance(raw_labels, list):
            print("Labels JSON file must be a list of {file/json_file, data} objects (from review-html).", file=sys.stderr)
            return 1
        for item in raw_labels:
            if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
                continue
            ref_name = str(item.get("file") or item.get("json_file") or "")
            stem = Path(ref_name).stem
            if stem:
                label_pairs.append((stem, item["data"]))
    else:
        for jp in sorted(labels_path.glob("*.json")):
            if jp.name.endswith(".audit.json") or jp.name == "batch_summary.json":
                continue
            obj = json.loads(jp.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                label_pairs.append((jp.stem, obj))

    examples: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    missing_sources: list[str] = []

    for stem, data in label_pairs:
        src_file = None
        for ext in (".txt", ".md", ".csv"):
            cand = source_dir / f"{stem}{ext}"
            if cand.exists():
                src_file = cand
                break
        if src_file is None:
            missing_sources.append(stem)
            continue

        if not args.allow_invalid:
            val = validate_extracted_fields(data)
            if not val["valid"]:
                rejected.append({"stem": stem, "errors": val["errors"]})
                continue

        src_text = src_file.read_text(encoding="utf-8").strip()
        examples.append(
            {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": src_text},
                    {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                ]
            }
        )

    rng = random.Random(args.seed)
    rng.shuffle(examples)
    if len(examples) >= 2 and args.val_ratio > 0:
        val_count = max(1, int(round(len(examples) * args.val_ratio)))
        val_rows = examples[:val_count]
        train_rows = examples[val_count:]
    else:
        train_rows = examples
        val_rows = []

    out_dir.mkdir(parents=True, exist_ok=True)
    train_path = out_dir / "train.jsonl"
    val_path = out_dir / "val.jsonl"
    train_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in train_rows)
    val_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in val_rows)
    train_path.write_text(train_text, encoding="utf-8")
    val_path.write_text(val_text, encoding="utf-8")

    manifest = {
        "train_file": str(train_path),
        "train_count": len(train_rows),
        "train_sha256": _sha256_bytes(train_text.encode("utf-8")),
        "val_file": str(val_path),
        "val_count": len(val_rows),
        "val_sha256": _sha256_bytes(val_text.encode("utf-8")),
        "rejected_invalid_count": len(rejected),
        "rejected_invalid": rejected,
        "missing_sources": missing_sources,
    }
    manifest_path = out_dir / "dataset_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if train_rows else 2


def _add_pipeline_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--ocr-model", help="Ollama VLM model for OCR (overrides --profile).")
    p.add_argument("--extract-model", help="Ollama model for JSON extraction (overrides --profile).")
    p.add_argument("--translate-model", help="Ollama translation model (overrides --profile).")
    p.add_argument("--arabize-model", help="Ollama Arabization model (overrides --profile).")
    p.add_argument("--lang", default="ara+eng", help="Expected languages for OCR (default: ara+eng).")
    p.add_argument("--schema", help="JSON schema file for extraction.")
    p.add_argument("--fields", help="Comma-separated field names for extraction.")
    p.add_argument("--from", dest="source_lang", default="en", help="Source language for translation.")
    p.add_argument("--translate-to", help="Optional target language to translate non-protected fields.")
    p.add_argument("--arabize", action="store_true", help="Arabize non-protected fields after extraction.")
    p.add_argument("--register", default="formal", help="Arabic register for --arabize.")
    p.add_argument("--glossary", help="JSON glossary path or alias 'kuwait'.")
    p.add_argument("--localize-keys", help="Comma-separated JSON keys allowed for translate/arabize.")
    p.add_argument("--protect-keys", help="Additional comma-separated JSON keys to protect.")
    p.add_argument("--dpi", type=int, default=200, help="PDF render DPI (default: 200).")
    p.add_argument("--max-pages", type=int, default=5, help="Max PDF pages to render (default: 5).")
    p.add_argument("--fallback-tesseract", action="store_true", help="Fallback to local Tesseract if Ollama fails.")
    p.add_argument("--cross-check", action="store_true", help="Cross-check literal keys against raw/Tesseract text.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="local_ai_ollama.py",
        description="Local Ollama integration for strict-data-entry (OCR, JSON extraction, translation, Arabization, fill, batch).",
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Ollama server URL (default: {DEFAULT_HOST})")
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES.keys()),
        default=None,
        help="Hardware preset profile: light (8GB), balanced (12-16GB), high (24GB+).",
    )
    parser.add_argument("--timeout", type=int, default=300, help="HTTP timeout in seconds (default: 300)")

    sub = parser.add_subparsers(dest="command", required=True)

    # status
    p_status = sub.add_parser("status", help="Check local Ollama server, profiles, and available tools.")
    p_status.add_argument("--json", action="store_true", help="Output JSON report.")
    p_status.set_defaults(func=cmd_status)

    # ocr
    p_ocr = sub.add_parser("ocr", help="Run local VLM OCR on an image or PDF.")
    p_ocr.add_argument("input", help="Path to image (.png/.jpg/...) or .pdf file.")
    p_ocr.add_argument("--model", help="Ollama VLM model tag (overrides --profile).")
    p_ocr.add_argument("--lang", default="ara+eng", help="Expected document languages (default: ara+eng).")
    p_ocr.add_argument("--schema", help="Optional JSON schema file for structured OCR output.")
    p_ocr.add_argument("--fields", help="Optional comma-separated fields to build a flat JSON schema.")
    p_ocr.add_argument("--dpi", type=int, default=200, help="PDF render DPI (default: 200).")
    p_ocr.add_argument("--max-pages", type=int, default=5, help="Max PDF pages to render (default: 5).")
    p_ocr.add_argument("--fallback-tesseract", action="store_true", help="Fallback to local Tesseract if Ollama fails.")
    p_ocr.add_argument("--output", "-o", help="Output file path (stdout if omitted).")
    p_ocr.set_defaults(func=cmd_ocr)

    # extract
    p_ext = sub.add_parser("extract", help="Extract strict JSON matching a schema/fields from text.")
    p_ext.add_argument("--file", "-f", help="Input UTF-8 text file.")
    p_ext.add_argument("--text", help="Inline input text.")
    p_ext.add_argument("--model", help="Ollama model tag (overrides --profile).")
    p_ext.add_argument("--schema", help="Path to JSON schema file.")
    p_ext.add_argument("--fields", help="Comma-separated field names for a flat string|null schema.")
    p_ext.add_argument("--output", "-o", help="Output JSON file path.")
    p_ext.set_defaults(func=cmd_extract)

    # translate
    p_tr = sub.add_parser("translate", help="Translate text or JSON fields locally with literal-key protection.")
    p_tr.add_argument("--file", "-f", help="Input file (text or JSON with --json).")
    p_tr.add_argument("--text", help="Inline input text or JSON string.")
    p_tr.add_argument("--model", help="Ollama translation model tag (overrides --profile).")
    p_tr.add_argument("--from", dest="source_lang", default="en", help="Source language (default: en).")
    p_tr.add_argument("--to", dest="target_lang", default="ar", help="Target language (default: ar).")
    p_tr.add_argument("--json", action="store_true", help="Treat input as JSON and protect literal keys.")
    p_tr.add_argument("--only-keys", help="Comma-separated JSON keys to translate (default: all non-protected).")
    p_tr.add_argument("--protect-keys", help="Additional comma-separated JSON keys to keep verbatim.")
    p_tr.add_argument("--output", "-o", help="Output file path.")
    p_tr.set_defaults(func=cmd_translate)

    # arabize
    p_ar = sub.add_parser("arabize", help="Arabize/localize text or JSON fields while protecting literals.")
    p_ar.add_argument("--file", "-f", help="Input file (text or JSON with --json).")
    p_ar.add_argument("--text", help="Inline input text or JSON string.")
    p_ar.add_argument("--model", help="Ollama Arabic model tag (overrides --profile).")
    p_ar.add_argument("--register", default="formal", help="Target Arabic style/register (default: formal).")
    p_ar.add_argument("--glossary", help="JSON glossary file or alias 'kuwait'.")
    p_ar.add_argument("--json", action="store_true", help="Treat input as JSON and protect literal keys.")
    p_ar.add_argument("--only-keys", help="Comma-separated JSON keys to arabize (default: all non-protected).")
    p_ar.add_argument("--protect-keys", help="Additional comma-separated JSON keys to keep verbatim.")
    p_ar.add_argument("--output", "-o", help="Output file path.")
    p_ar.set_defaults(func=cmd_arabize)

    # pipeline
    p_pipe = sub.add_parser("pipeline", help="End-to-end: OCR/read -> extract JSON -> optional translate/arabize.")
    p_pipe.add_argument("input", help="Input file (image, PDF, or UTF-8 text).")
    _add_pipeline_common_args(p_pipe)
    p_pipe.add_argument("--validate-ids", action="store_true", help="Fail with exit 2 if Civil ID/IBAN/phone/email invalid.")
    p_pipe.add_argument("--output", "-o", help="Output JSON file path.")
    p_pipe.add_argument("--audit-file", help="Optional SHA-256 audit metadata JSON output path.")
    p_pipe.set_defaults(func=cmd_pipeline)

    # extract-and-fill
    p_fill = sub.add_parser(
        "extract-and-fill",
        help="Run pipeline -> validate Kuwait Civil ID/IBAN/phone/email -> strictly fill DOCX/XLSX/PDF.",
    )
    p_fill.add_argument("input", help="Input file (image, PDF, or UTF-8 text).")
    p_fill.add_argument("template", help="Template file (.docx, .xlsx, or fillable .pdf).")
    p_fill.add_argument("output", help="Output filled file path.")
    p_fill.add_argument("--data-out", help="Optional path for the extracted intermediate JSON.")
    _add_pipeline_common_args(p_fill)
    p_fill.set_defaults(func=cmd_extract_and_fill)

    # batch
    p_batch = sub.add_parser("batch", help="Batch-process a directory with SHA-256 resume and summary JSON.")
    p_batch.add_argument("input_dir", help="Input directory containing images, PDFs, or text files.")
    p_batch.add_argument("output_dir", help="Output directory for JSON, audit files, and batch_summary.json.")
    p_batch.add_argument("--resume", action="store_true", help="Skip files already processed with matching SHA-256.")
    p_batch.add_argument("--validate-ids", action="store_true", help="Validate recognized ID/IBAN/phone/email fields.")
    p_batch.add_argument("--export-csv", help="Optional path to export all batch rows as UTF-8 BOM CSV.")
    p_batch.add_argument("--export-xlsx", help="Optional path to export all batch rows as text-safe Excel (.xlsx).")
    _add_pipeline_common_args(p_batch)
    p_batch.set_defaults(func=cmd_batch)

    # review-html
    p_rev = sub.add_parser("review-html", help="Generate an interactive RTL Arabic HTML review page from batch output.")
    p_rev.add_argument("batch_dir", help="Batch output directory containing *.json and *.json.audit.json files.")
    p_rev.add_argument("--all", action="store_true", help="Include clean records as well as flagged ones.")
    p_rev.add_argument("--output", "-o", help="Output HTML file path (default: <batch_dir>/review.html).")
    p_rev.set_defaults(func=cmd_review_html)

    # setup-script
    p_setup = sub.add_parser("setup-script", help="Generate a shell (.sh) or PowerShell (.ps1) setup script for a profile.")
    p_setup.add_argument("--format", choices=("sh", "ps1"), default="sh", help="Output script format (default: sh).")
    p_setup.add_argument("--output", "-o", help="Optional output file path (stdout if omitted).")
    p_setup.set_defaults(func=cmd_setup_script)

    # prepare-dataset
    p_ds = sub.add_parser("prepare-dataset", help="Build validated train.jsonl/val.jsonl datasets for QLoRA fine-tuning.")
    p_ds.add_argument("source_dir", help="Directory containing source .txt/.md/.csv files.")
    p_ds.add_argument("labels", help="Batch JSON directory or reviewed_corrected.json file from review-html.")
    p_ds.add_argument("output_dir", help="Output directory for train.jsonl, val.jsonl, and dataset_manifest.json.")
    p_ds.add_argument("--val-ratio", type=float, default=0.15, help="Validation split ratio (default: 0.15).")
    p_ds.add_argument("--seed", type=int, default=42, help="Random seed for split (default: 42).")
    p_ds.add_argument("--system-prompt", help="Optional custom system prompt for training examples.")
    p_ds.add_argument("--allow-invalid", action="store_true", help="Include records even if ID validation fails.")
    p_ds.set_defaults(func=cmd_prepare_dataset)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
