"""Offline Post-Fill QA Verifier for Kuwait Forms Master (PDF AcroForm, DOCX, XBRL/Qayd).

Read-only verifier: never modifies input files. Maps detected issues to Kuwait Forms Master's
official error-routing protocol (`return_to_stage`: 01, 03, 04) and returns `execution_authorized: False`.
"""
from __future__ import annotations

import argparse
import decimal
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
import validate_kuwait

_PLACEHOLDER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("mustache_placeholder", re.compile(r"\{\{[^{}]+\}\}")),
    ("tbd_placeholder", re.compile(r"\[(?:TBD|TODO|INSERT[^\]]*)\]", re.IGNORECASE)),
    ("arabic_prompt_placeholder", re.compile(r"\[(?:أدخل|اكتب|ضع|حدد)[^\]]+\]")),
    ("dropdown_default_placeholder", re.compile(r"(?:^|\s)---(?:\s*اختار|\s*اختر|\s*select|\s*$)", re.IGNORECASE)),
]

_CIVIL_ID_RE = re.compile(r"(?<!\d)([123]\d{11})(?!\d)")
_KW_IBAN_RE = re.compile(r"\b(KW[0-9A-Z]{28})\b")
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _check_arabic_filename_policy(path: Path) -> list[dict[str, Any]]:
    stem = path.stem
    issues: list[dict[str, Any]] = []
    if "-" in stem or "_" in stem:
        issues.append({
            "code": "FILENAME_SEPARATOR_POLICY",
            "severity": "warning",
            "return_to_stage": "04",
            "message": f"Filename stem contains '-' or '_': {path.name!r} (Kuwait policy requires spaces only).",
        })
    return issues


def _find_placeholders(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for kind, pat in _PLACEHOLDER_PATTERNS:
        for m in pat.finditer(text):
            found.append({"kind": kind, "match": m.group(0)})
    return found


def _validate_embedded_kuwait_ids(text: str, location: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    seen_cid: set[str] = set()
    for m in _CIVIL_ID_RE.finditer(text):
        cid = m.group(1)
        if cid in seen_cid:
            continue
        seen_cid.add(cid)
        res = validate_kuwait.validate_paci(cid)
        if not res.get("valid"):
            issues.append({
                "code": "INVALID_KUWAIT_CIVIL_ID",
                "severity": "error",
                "return_to_stage": "03",
                "location": location,
                "value": cid,
                "message": res.get("error") or "Invalid Kuwait PACI Civil ID checksum/date.",
            })

    seen_iban: set[str] = set()
    for m in _KW_IBAN_RE.finditer(text.upper()):
        iban = m.group(1)
        if iban in seen_iban:
            continue
        seen_iban.add(iban)
        res = validate_kuwait.validate_kuwait_iban(iban)
        if not res.get("valid"):
            issues.append({
                "code": "INVALID_KUWAIT_IBAN",
                "severity": "error",
                "return_to_stage": "03",
                "location": location,
                "value": iban,
                "message": res.get("error") or "Invalid Kuwait IBAN format or Mod-97 checksum.",
            })
    return issues


def _highest_stage(issues: list[dict[str, Any]]) -> str | None:
    priority = {"01": 1, "03": 2, "04": 3}
    stages = [i["return_to_stage"] for i in issues if i.get("severity") == "error" and i.get("return_to_stage")]
    if not stages:
        return None
    return min(stages, key=lambda s: priority.get(s, 99))


def verify_acroform_pdf(
    pdf_path: str | Path,
    *,
    required_fields: list[str] | None = None,
    expected_values: dict[str, str] | None = None,
    check_filename_policy: bool = False,
) -> dict[str, Any]:
    """Post-fill verification for interactive AcroForm PDF files."""
    path = portable_guard.reject_symlink_path(pdf_path)
    issues: list[dict[str, Any]] = []
    if not path.is_file():
        return {
            "ok": False,
            "format": "pdf_acroform",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "FILE_NOT_FOUND", "severity": "error", "return_to_stage": "01", "message": "File not found."}],
            "execution_authorized": False,
        }

    if check_filename_policy or _ARABIC_CHAR_RE.search(path.stem):
        issues.extend(_check_arabic_filename_policy(path))

    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        fields = reader.get_fields() or {}
    except Exception as exc:
        return {
            "ok": False,
            "format": "pdf_acroform",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "CORRUPT_PDF", "severity": "error", "return_to_stage": "01", "message": str(exc)}],
            "execution_authorized": False,
        }

    root = reader.trailer.get("/Root", {})
    acroform = root.get("/AcroForm")
    if hasattr(acroform, "get_object"):
        acroform = acroform.get_object()
    need_appearances = bool(acroform.get("/NeedAppearances")) if isinstance(acroform, dict) else False

    filled_count = 0
    empty_count = 0
    field_values: dict[str, str] = {}

    for fname, fobj in fields.items():
        raw_val = fobj.get("/V")
        val_str = "" if raw_val is None else str(raw_val).strip()
        field_values[fname] = val_str
        if val_str and val_str not in ("/Off", "Off"):
            filled_count += 1
        else:
            empty_count += 1

        for ph in _find_placeholders(val_str):
            issues.append({
                "code": "LEFTOVER_PLACEHOLDER",
                "severity": "error",
                "return_to_stage": "04",
                "location": fname,
                "message": f"Leftover placeholder {ph['match']!r} ({ph['kind']}) in field {fname!r}.",
            })

        max_len = fobj.get("/MaxLen")
        if max_len is not None:
            try:
                ml = int(max_len)
                if ml > 0 and len(val_str) > ml:
                    issues.append({
                        "code": "MAXLEN_TRUNCATION",
                        "severity": "error",
                        "return_to_stage": "04",
                        "location": fname,
                        "message": f"Value length {len(val_str)} exceeds /MaxLen {ml} in field {fname!r}.",
                    })
            except (TypeError, ValueError):
                pass

        if val_str:
            issues.extend(_validate_embedded_kuwait_ids(val_str, location=fname))

    if filled_count > 0 and not need_appearances:
        issues.append({
            "code": "MISSING_NEED_APPEARANCES",
            "severity": "warning",
            "return_to_stage": "04",
            "message": "/AcroForm does not set /NeedAppearances true; some PDF viewers may render blank field values.",
        })

    for req in (required_fields or []):
        if not field_values.get(req) or field_values.get(req) in ("/Off", "Off"):
            issues.append({
                "code": "MISSING_REQUIRED_FIELD",
                "severity": "error",
                "return_to_stage": "04",
                "location": req,
                "message": f"Required field {req!r} is missing or empty.",
            })

    for k, exp in (expected_values or {}).items():
        actual = field_values.get(k, "")
        if str(exp).strip() not in actual:
            issues.append({
                "code": "EXPECTED_VALUE_MISMATCH",
                "severity": "error",
                "return_to_stage": "04",
                "location": k,
                "message": f"Expected {exp!r} in field {k!r}, found {actual!r}.",
            })

    errors = [i for i in issues if i["severity"] == "error"]
    return {
        "ok": len(errors) == 0,
        "format": "pdf_acroform",
        "file": path.name,
        "page_count": len(reader.pages),
        "total_fields": len(fields),
        "filled_fields": filled_count,
        "empty_fields": empty_count,
        "need_appearances": need_appearances,
        "error_count": len(errors),
        "warning_count": len(issues) - len(errors),
        "return_to_stage": _highest_stage(issues),
        "issues": issues,
        "execution_authorized": False,
    }


def verify_docx_form(
    docx_path: str | Path,
    *,
    expected_values: dict[str, str] | None = None,
    check_filename_policy: bool = False,
) -> dict[str, Any]:
    """Post-fill structural, placeholder, and Kuwait ID/IBAN verification for DOCX forms."""
    path = portable_guard.reject_symlink_path(docx_path)
    issues: list[dict[str, Any]] = []
    if not path.is_file():
        return {
            "ok": False,
            "format": "docx",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "FILE_NOT_FOUND", "severity": "error", "return_to_stage": "01", "message": "File not found."}],
            "execution_authorized": False,
        }

    if check_filename_policy or _ARABIC_CHAR_RE.search(path.stem):
        issues.extend(_check_arabic_filename_policy(path))

    try:
        portable_guard.archive_layout(path)
        with zipfile.ZipFile(path, "r") as zf:
            xml_parts = [
                name for name in zf.namelist()
                if name == "word/document.xml"
                or re.match(r"^word/(?:header|footer)\d*\.xml$", name)
            ]
            if "word/document.xml" not in xml_parts:
                raise ValueError("Missing word/document.xml in DOCX archive.")
            texts: list[str] = []
            for part in xml_parts:
                root = ET.fromstring(zf.read(part))
                part_text = "".join(el.text or "" for el in root.iter() if _local_name(el.tag) == "t")
                texts.append(part_text)
                for ph in _find_placeholders(part_text):
                    issues.append({
                        "code": "LEFTOVER_PLACEHOLDER",
                        "severity": "error",
                        "return_to_stage": "04",
                        "location": part,
                        "message": f"Leftover placeholder {ph['match']!r} ({ph['kind']}) in {part}.",
                    })
                issues.extend(_validate_embedded_kuwait_ids(part_text, location=part))
            full_text = "\n".join(texts)
    except Exception as exc:
        return {
            "ok": False,
            "format": "docx",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "CORRUPT_OR_UNSAFE_DOCX", "severity": "error", "return_to_stage": "01", "message": str(exc)}],
            "execution_authorized": False,
        }

    for k, exp in (expected_values or {}).items():
        if str(exp).strip() not in full_text:
            issues.append({
                "code": "EXPECTED_VALUE_MISSING",
                "severity": "error",
                "return_to_stage": "04",
                "location": k,
                "message": f"Expected value {exp!r} for {k!r} not found in DOCX text.",
            })

    errors = [i for i in issues if i["severity"] == "error"]
    return {
        "ok": len(errors) == 0,
        "format": "docx",
        "file": path.name,
        "parts_checked": len(xml_parts),
        "error_count": len(errors),
        "warning_count": len(issues) - len(errors),
        "return_to_stage": _highest_stage(issues),
        "issues": issues,
        "execution_authorized": False,
    }


def verify_xbrl_instance(
    xbrl_path: str | Path,
    *,
    check_kwd_precision: bool = True,
) -> dict[str, Any]:
    """Structural & numeric validation for XBRL / Qayd XML instance documents (or ZIP containing one)."""
    path = portable_guard.reject_symlink_path(xbrl_path)
    issues: list[dict[str, Any]] = []
    if not path.is_file():
        return {
            "ok": False,
            "format": "xbrl",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "FILE_NOT_FOUND", "severity": "error", "return_to_stage": "01", "message": "File not found."}],
            "execution_authorized": False,
        }

    try:
        if path.suffix.lower() == ".zip":
            portable_guard.archive_layout(path)
            with zipfile.ZipFile(path, "r") as zf:
                xml_members = [n for n in zf.namelist() if n.lower().endswith((".xbrl", ".xml"))]
                if not xml_members:
                    raise ValueError("No .xbrl or .xml instance found inside ZIP.")
                xml_bytes = zf.read(xml_members[0])
        else:
            xml_bytes = path.read_bytes()
        root = ET.fromstring(xml_bytes)
    except Exception as exc:
        return {
            "ok": False,
            "format": "xbrl",
            "file": path.name,
            "return_to_stage": "01",
            "issues": [{"code": "INVALID_XBRL_XML", "severity": "error", "return_to_stage": "01", "message": str(exc)}],
            "execution_authorized": False,
        }

    if _local_name(root.tag).lower() != "xbrl":
        issues.append({
            "code": "INVALID_XBRL_ROOT",
            "severity": "error",
            "return_to_stage": "01",
            "message": f"Root element is {root.tag!r}; expected <xbrl>.",
        })

    schema_refs: list[str] = []
    contexts: set[str] = set()
    units: dict[str, str] = {}
    facts_count = 0
    numeric_facts_count = 0

    for child in list(root):
        lname = _local_name(child.tag)
        if lname == "schemaRef":
            for k, v in child.attrib.items():
                if _local_name(k) == "href" and v.strip():
                    schema_refs.append(v.strip())
        elif lname == "context":
            cid = child.attrib.get("id", "").strip()
            if cid:
                contexts.add(cid)
            else:
                issues.append({
                    "code": "CONTEXT_MISSING_ID",
                    "severity": "error",
                    "return_to_stage": "03",
                    "message": "Found <context> element without an 'id' attribute.",
                })
        elif lname == "unit":
            uid = child.attrib.get("id", "").strip()
            measure_txt = " ".join(
                (el.text or "").strip() for el in child.iter() if _local_name(el.tag) == "measure"
            )
            if uid:
                units[uid] = measure_txt
            else:
                issues.append({
                    "code": "UNIT_MISSING_ID",
                    "severity": "error",
                    "return_to_stage": "03",
                    "message": "Found <unit> element without an 'id' attribute.",
                })

    if not schema_refs:
        issues.append({
            "code": "MISSING_SCHEMA_REF",
            "severity": "warning",
            "return_to_stage": "01",
            "message": "No <link:schemaRef xlink:href=...> found in XBRL instance.",
        })

    structural_tags = {"schemaRef", "linkbaseRef", "roleRef", "arcroleRef", "context", "unit", "footnoteLink"}
    for child in list(root):
        lname = _local_name(child.tag)
        if lname in structural_tags:
            continue
        ctx_ref = child.attrib.get("contextRef")
        if ctx_ref is None:
            continue
        facts_count += 1
        if ctx_ref not in contexts:
            issues.append({
                "code": "ORPHANED_CONTEXT_REF",
                "severity": "error",
                "return_to_stage": "03",
                "location": lname,
                "message": f"Fact <{lname}> references undeclared contextRef={ctx_ref!r}.",
            })

        unit_ref = child.attrib.get("unitRef")
        text_val = (child.text or "").strip()
        for ph in _find_placeholders(text_val):
            issues.append({
                "code": "LEFTOVER_PLACEHOLDER",
                "severity": "error",
                "return_to_stage": "04",
                "location": lname,
                "message": f"Leftover placeholder {ph['match']!r} in XBRL fact <{lname}>.",
            })

        if unit_ref is not None:
            numeric_facts_count += 1
            if unit_ref not in units:
                issues.append({
                    "code": "ORPHANED_UNIT_REF",
                    "severity": "error",
                    "return_to_stage": "03",
                    "location": lname,
                    "message": f"Numeric fact <{lname}> references undeclared unitRef={unit_ref!r}.",
                })
            is_nil = any(_local_name(k) == "nil" and v.lower() == "true" for k, v in child.attrib.items())
            if not is_nil:
                try:
                    dec = decimal.Decimal(text_val)
                    if not dec.is_finite():
                        raise decimal.InvalidOperation("Non-finite decimal")
                    if check_kwd_precision and "KWD" in units.get(unit_ref, "").upper():
                        exp = dec.as_tuple().exponent
                        if isinstance(exp, int) and exp < -3:
                            issues.append({
                                "code": "KWD_PRECISION_EXCEEDED",
                                "severity": "warning",
                                "return_to_stage": "03",
                                "location": lname,
                                "message": f"KWD fact <{lname}> has more than 3 decimal places ({text_val}).",
                            })
                except (decimal.InvalidOperation, ValueError):
                    issues.append({
                        "code": "INVALID_NUMERIC_FACT",
                        "severity": "error",
                        "return_to_stage": "03",
                        "location": lname,
                        "message": f"Numeric fact <{lname}> has non-decimal value {text_val!r}.",
                    })

    errors = [i for i in issues if i["severity"] == "error"]
    return {
        "ok": len(errors) == 0,
        "format": "xbrl",
        "file": path.name,
        "schema_refs": schema_refs,
        "contexts_count": len(contexts),
        "units_count": len(units),
        "facts_count": facts_count,
        "numeric_facts_count": numeric_facts_count,
        "error_count": len(errors),
        "warning_count": len(issues) - len(errors),
        "return_to_stage": _highest_stage(issues),
        "issues": issues,
        "execution_authorized": False,
    }


def verify_filled_form(
    file_path: str | Path,
    *,
    required_fields: list[str] | None = None,
    expected_values: dict[str, str] | None = None,
    check_filename_policy: bool = False,
) -> dict[str, Any]:
    """Auto-dispatch post-fill verification by file extension (.pdf, .docx, .xml, .xbrl, .zip)."""
    path = Path(file_path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return verify_acroform_pdf(
            path,
            required_fields=required_fields,
            expected_values=expected_values,
            check_filename_policy=check_filename_policy,
        )
    if ext == ".docx":
        return verify_docx_form(
            path,
            expected_values=expected_values,
            check_filename_policy=check_filename_policy,
        )
    if ext in (".xml", ".xbrl", ".zip"):
        return verify_xbrl_instance(path)
    return {
        "ok": False,
        "format": "unsupported",
        "file": path.name,
        "return_to_stage": "01",
        "issues": [{"code": "UNSUPPORTED_EXTENSION", "severity": "error", "return_to_stage": "01", "message": f"Unsupported file extension: {ext!r}"}],
        "execution_authorized": False,
    }


_BATCH_QA_EXTS = {".pdf", ".docx", ".xml", ".xbrl", ".zip"}


def verify_batch_outputs(
    targets: str | Path | list[str | Path],
    *,
    required_fields: list[str] | None = None,
    expected_values: dict[str, str] | None = None,
    check_filename_policy: bool = False,
) -> dict[str, Any]:
    """Read-only batch post-fill QA verifier over a directory or list of filled form files."""
    files: list[Path] = []
    if isinstance(targets, (str, Path)):
        tp = Path(targets)
        portable_guard.reject_symlink_path(tp)
        if tp.is_dir():
            files = sorted(
                p for p in tp.iterdir()
                if p.is_file() and not p.is_symlink() and p.suffix.lower() in _BATCH_QA_EXTS
            )
        else:
            files = [tp]
    elif isinstance(targets, list):
        for item in targets:
            p = Path(item)
            portable_guard.reject_symlink_path(p)
            if p.is_dir():
                files.extend(
                    c for c in sorted(p.iterdir())
                    if c.is_file() and not c.is_symlink() and c.suffix.lower() in _BATCH_QA_EXTS
                )
            else:
                files.append(p)
    else:
        return {
            "schema": "kuwait-forms-master/batch-post-fill-qa/v1",
            "ok": False,
            "total_files": 0,
            "passed_count": 0,
            "failed_count": 0,
            "worst_return_to_stage": "01",
            "reports": [],
            "errors": ["invalid_targets:expected_path_or_list"],
            "execution_authorized": False,
        }

    if not files:
        return {
            "schema": "kuwait-forms-master/batch-post-fill-qa/v1",
            "ok": False,
            "total_files": 0,
            "passed_count": 0,
            "failed_count": 0,
            "worst_return_to_stage": "01",
            "reports": [],
            "errors": ["no_supported_files_found"],
            "execution_authorized": False,
        }

    reports: list[dict[str, Any]] = []
    passed_count = 0
    failed_count = 0
    stage_priority = {"01": 1, "03": 2, "04": 3}
    stages_seen: list[str] = []

    for f in files:
        rep = verify_filled_form(
            f,
            required_fields=required_fields,
            expected_values=expected_values,
            check_filename_policy=check_filename_policy,
        )
        reports.append(rep)
        if rep.get("ok"):
            passed_count += 1
        else:
            failed_count += 1
            if rep.get("return_to_stage"):
                stages_seen.append(str(rep["return_to_stage"]))

    worst_stage = min(stages_seen, key=lambda s: stage_priority.get(s, 99)) if stages_seen else None
    return {
        "schema": "kuwait-forms-master/batch-post-fill-qa/v1",
        "ok": failed_count == 0 and len(reports) > 0,
        "total_files": len(reports),
        "passed_count": passed_count,
        "failed_count": failed_count,
        "worst_return_to_stage": worst_stage,
        "reports": reports,
        "execution_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline Post-Fill QA Verifier for Kuwait Forms Master (PDF AcroForm, DOCX, XBRL)."
    )
    parser.add_argument("files", nargs="+", help="Path(s) to filled PDF, DOCX, XBRL/XML file(s) or a directory.")
    parser.add_argument("--batch", action="store_true", help="Force batch post-fill QA output schema.")
    parser.add_argument("--required", help="Comma-separated required AcroForm field names.")
    parser.add_argument("--expected-json", help="JSON object mapping field/label to expected substring.")
    parser.add_argument("--check-filename", action="store_true", help="Enforce Arabic filename spacing policy.")
    parser.add_argument("--compact", action="store_true", help="Compact JSON output.")
    args = parser.parse_args(argv)

    req = [x.strip() for x in args.required.split(",") if x.strip()] if args.required else None
    exp = json.loads(args.expected_json) if args.expected_json else None
    is_batch = args.batch or len(args.files) > 1 or Path(args.files[0]).is_dir()
    if is_batch:
        result = verify_batch_outputs(
            args.files if len(args.files) > 1 else args.files[0],
            required_fields=req,
            expected_values=exp,
            check_filename_policy=args.check_filename,
        )
    else:
        result = verify_filled_form(
            args.files[0],
            required_fields=req,
            expected_values=exp,
            check_filename_policy=args.check_filename,
        )
    if args.compact:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
