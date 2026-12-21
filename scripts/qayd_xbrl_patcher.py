#!/usr/bin/env python3
"""
SmartForms v6.3 — MOCI Kuwait «قيد» XBRL (.xlsm) Pure ZIP/XML Patcher & Auditor
NEVER saves via openpyxl (preserves vbaProject.bin, vbaProjectSignature*.bin,
x14:dataValidations, extLst, and sheetProtection 100% intact).
"""
import argparse
import datetime
from decimal import Decimal, InvalidOperation
import json
import math
import os
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple
from defusedxml import ElementTree as ET

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

MANDATORY_DISCLOSURE_CELLS = [
    "D10", "D11", "D13", "D15", "D17", "D18", "D23", "D47",
    "D75", "D77", "D79", "D82", "D84", "D89", "D98", "D103",
]


def _safe_rollback(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def date_to_excel_serial(date_str: str) -> int:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            dt = datetime.datetime.strptime(date_str.strip(), fmt).date()
            return (dt - datetime.date(1899, 12, 30)).days
        except ValueError:
            continue
    raise ValueError(f"تنسيق تاريخ غير مدعوم لتحويل Excel التسلسلي: {date_str}")


def _col_to_num(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def _split_cell_ref(ref: str) -> Tuple[str, int]:
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", ref.strip())
    if not m:
        raise ValueError(f"مرجع خلية غير صالح: {ref}")
    return m.group(1).upper(), int(m.group(2))


def resolve_sheet_paths(zf: zipfile.ZipFile) -> Dict[str, str]:
    """Dynamically resolve sheet display names to xl/worksheets/sheet*.xml paths."""
    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
    rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rid_to_target: Dict[str, str] = {}
    for rel in rels_root.findall(f"{{{NS_PKG_REL}}}Relationship"):
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "").lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        rid_to_target[rid] = target

    mapping: Dict[str, str] = {}
    sheets_el = wb_root.find(f"{{{NS_MAIN}}}sheets")
    if sheets_el is not None:
        for sh in sheets_el.findall(f"{{{NS_MAIN}}}sheet"):
            name = sh.attrib.get("name", "")
            rid = sh.attrib.get(f"{{{NS_REL}}}id", "")
            if name and rid in rid_to_target:
                mapping[name] = rid_to_target[rid]
    return mapping


def _patch_sheet_xml(xml_bytes: bytes, cell_updates: Dict[str, Any], clear_formula_cache: bool = True) -> bytes:
    """
    Patch specific cells in a worksheet XML while preserving all namespaces,
    extLst (x14:dataValidations), sheetProtection, styles, and formulas.
    """
    from lxml import etree
    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    root = etree.fromstring(xml_bytes, parser)
    q_main = f"{{{NS_MAIN}}}"

    sheet_data = root.find(f"{q_main}sheetData")
    if sheet_data is None:
        raise ValueError("ورقة العمل لا تحتوي على عنصر sheetData.")

    # Clear cached formula values so Excel recalculates cleanly on open
    if clear_formula_cache:
        for c_el in sheet_data.iter(f"{q_main}c"):
            f_el = c_el.find(f"{q_main}f")
            if f_el is not None:
                v_el = c_el.find(f"{q_main}v")
                if v_el is not None:
                    c_el.remove(v_el)

    # Index existing rows
    rows_by_idx: Dict[int, Any] = {}
    for r_el in sheet_data.findall(f"{q_main}row"):
        r_attr = r_el.attrib.get("r")
        if r_attr and r_attr.isdigit():
            rows_by_idx[int(r_attr)] = r_el

    for ref, val in cell_updates.items():
        col, row_num = _split_cell_ref(ref)
        ref_norm = f"{col}{row_num}"

        # Ensure row exists
        row_el = rows_by_idx.get(row_num)
        if row_el is None:
            row_el = etree.Element(f"{q_main}row", r=str(row_num))
            inserted = False
            for existing in sheet_data.findall(f"{q_main}row"):
                er = int(existing.attrib.get("r", "0"))
                if er > row_num:
                    sheet_data.insert(list(sheet_data).index(existing), row_el)
                    inserted = True
                    break
            if not inserted:
                sheet_data.append(row_el)
            rows_by_idx[row_num] = row_el

        # Find or create cell
        cell_el = None
        for c in row_el.findall(f"{q_main}c"):
            if c.attrib.get("r") == ref_norm:
                cell_el = c
                break
        if cell_el is None:
            cell_el = etree.Element(f"{q_main}c", r=ref_norm)
            target_col_n = _col_to_num(col)
            inserted = False
            for existing_c in row_el.findall(f"{q_main}c"):
                ec_col, _ = _split_cell_ref(existing_c.attrib.get("r", "A1"))
                if _col_to_num(ec_col) > target_col_n:
                    row_el.insert(list(row_el).index(existing_c), cell_el)
                    inserted = True
                    break
            if not inserted:
                row_el.append(cell_el)

        # Protect formula cells from accidental overwrite
        if cell_el.find(f"{q_main}f") is not None:
            raise ValueError(f"ممنوع الكتابة فوق خلية تحتوي معادلة: {ref_norm}")

        # Remove old children (<v>, <is>)
        for child in list(cell_el):
            cell_el.remove(child)

        if val is None or val == "":
            cell_el.attrib.pop("t", None)
            continue

        # Support explicit date object {"date": "2024-12-31"}
        if isinstance(val, dict) and "date" in val:
            serial = date_to_excel_serial(str(val["date"]))
            cell_el.attrib.pop("t", None)
            v_el = etree.SubElement(cell_el, f"{q_main}v")
            v_el.text = str(serial)
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError(f"قيمة عددية غير منتهية (NaN/Inf) غير مسموحة في الخلية {ref_norm}: {val!r}")
            cell_el.attrib.pop("t", None)
            v_el = etree.SubElement(cell_el, f"{q_main}v")
            v_el.text = str(val)
        else:
            cell_el.attrib["t"] = "inlineStr"
            is_el = etree.SubElement(cell_el, f"{q_main}is")
            t_el = etree.SubElement(is_el, f"{q_main}t")
            s_val = str(val)
            # L0 Formula Injection Guard: neutralize leading formula/control/BiDi triggers in untrusted text cells
            import unicodedata as _ud
            _clean_lead = s_val
            while _clean_lead and (
                _clean_lead[0].isspace()
                or _ud.category(_clean_lead[0]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs")
            ):
                _clean_lead = _clean_lead[1:]
            _is_formula_risk = (
                bool(s_val)
                and not re.fullmatch(r"-?\d+(?:\.\d+)?", s_val)
                and (
                    s_val[0] in ("=", "+", "-", "@", "|", "\t", "\r", "\n")
                    or (_clean_lead and _clean_lead[0] in ("=", "+", "-", "@", "|", "\t", "\r", "\n"))
                )
            )
            if _is_formula_risk:
                s_val = "'" + s_val
            if s_val.startswith(" ") or s_val.endswith(" ") or "\n" in s_val:
                t_el.attrib[XML_SPACE] = "preserve"
            t_el.text = s_val

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _force_full_calc(wb_xml_bytes: bytes) -> bytes:
    from lxml import etree
    safe_parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    root = etree.fromstring(wb_xml_bytes, safe_parser)
    q_main = f"{{{NS_MAIN}}}"
    calc_pr = root.find(f"{q_main}calcPr")
    if calc_pr is None:
        calc_pr = etree.SubElement(root, f"{q_main}calcPr")
    calc_pr.attrib["fullCalcOnLoad"] = "1"
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def audit_financials(audit_data: Dict[str, Any], patched_sheets: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    Cross-sheet deterministic financial reconciliation & mandatory/conditional disclosure audit.
    audit_data optional keys:
      - audit_no, fiscal_year
      - balance_sheet: {"current": {"assets": X, "equity": Y, "liabilities": Z, "cash": C}, "prior": {...}}
      - pnl: {"current": {"revenues": R, "expenses": E, "net_profit": NP}, "prior": {...}}
      - cash_flow: {"current": {"ending_cash": C, "net_profit": NP}, "prior": {...}}
      - equity: {"current": {"opening": O, "ending": E, "net_profit": NP, "reserve_transfer_sum": 0}, "prior": {"ending": PE}}
      - required_conditional_notes: ["D41", "D45", ...]
    """
    errors: List[str] = []
    warnings: List[str] = []

    def _to_finite_dec(val: Any, label: str) -> Optional[Decimal]:
        if isinstance(val, bool) or val is None:
            errors.append(f"قيمة مالية غير صالحة ({label}): {val!r}.")
            return None
        try:
            d = Decimal(str(val).strip())
        except (InvalidOperation, ValueError, TypeError):
            errors.append(f"قيمة مالية غير رقمية ({label}): {val!r}.")
            return None
        if not d.is_finite():
            errors.append(f"قيمة مالية غير منتهية NaN/Infinity ({label}): {val!r}.")
            return None
        return d

    tol_dec = _to_finite_dec(audit_data.get("tolerance", 1.0), "tolerance")
    if tol_dec is None or tol_dec < 0:
        if tol_dec is not None and tol_dec < 0:
            errors.append(f"قيمة هامش السماحية (tolerance) لا يمكن أن تكون سالبة: {tol_dec}.")
        tol = Decimal("1.0")
    else:
        tol = tol_dec

    # 1. Audit number vs Fiscal Year prefix
    audit_no = str(audit_data.get("audit_no", "") or "").strip()
    fy = str(audit_data.get("fiscal_year", "") or "").strip()
    if audit_no and fy and len(fy) == 4:
        if not audit_no.startswith(fy[2:]):
            errors.append(f"عدم تطابق رقم التوثيق ({audit_no}) مع السنة المالية ({fy})؛ يجب أن يبدأ بـ {fy[2:]}.")

    # 2. Balance Sheet tie-out
    bs = audit_data.get("balance_sheet", {})
    for period in ("current", "prior"):
        p = bs.get(period)
        if not p:
            continue
        assets = _to_finite_dec(p.get("assets", 0), f"balance_sheet.{period}.assets")
        equity_v = _to_finite_dec(p.get("equity", 0), f"balance_sheet.{period}.equity")
        liab_v = _to_finite_dec(p.get("liabilities", 0), f"balance_sheet.{period}.liabilities")
        if assets is not None and equity_v is not None and liab_v is not None:
            eq_liab = equity_v + liab_v
            if abs(assets - eq_liab) > tol:
                errors.append(f"عدم توازن المركز المالي ({period}): الأصول ({assets:,.3f}) != حقوق الملكية + الخصوم ({eq_liab:,.3f}).")

    # 3. P&L sign convention & tie-out
    pnl = audit_data.get("pnl", {})
    cf = audit_data.get("cash_flow", {})
    eq = audit_data.get("equity", {})
    for period in ("current", "prior"):
        p = pnl.get(period)
        if p:
            exp_v = _to_finite_dec(p.get("expenses", 0), f"pnl.{period}.expenses")
            if exp_v is not None and exp_v > 0:
                errors.append(f"مخالفة قاعدة الإشارات في الأرباح والخسائر ({period}): يجب إدخال المصروفات بقيم سالبة.")
            np_pnl_raw = p.get("net_profit")
            if np_pnl_raw is not None:
                np_pnl = _to_finite_dec(np_pnl_raw, f"pnl.{period}.net_profit")
                cf_p = cf.get(period, {})
                if cf_p.get("net_profit") is not None:
                    np_cf = _to_finite_dec(cf_p["net_profit"], f"cash_flow.{period}.net_profit")
                    if np_pnl is not None and np_cf is not None and abs(np_pnl - np_cf) > tol:
                        errors.append(f"عدم تطابق صافي الربح بين الأرباح والخسائر والتدفقات النقدية ({period}).")
                eq_p = eq.get(period, {})
                if eq_p.get("net_profit") is not None:
                    np_eq = _to_finite_dec(eq_p["net_profit"], f"equity.{period}.net_profit")
                    if np_pnl is not None and np_eq is not None and abs(np_pnl - np_eq) > tol:
                        errors.append(f"عدم تطابق صافي الربح بين الأرباح والخسائر وحقوق الملكية ({period}).")

    # 4. Cash tie-out
    for period in ("current", "prior"):
        bs_p = bs.get(period, {})
        cf_p = cf.get(period, {})
        if bs_p.get("cash") is not None and cf_p.get("ending_cash") is not None:
            bs_cash = _to_finite_dec(bs_p["cash"], f"balance_sheet.{period}.cash")
            cf_cash = _to_finite_dec(cf_p["ending_cash"], f"cash_flow.{period}.ending_cash")
            if bs_cash is not None and cf_cash is not None and abs(bs_cash - cf_cash) > tol:
                errors.append(f"عدم تطابق النقد آخر الفترة بين التدفقات النقدية والمركز المالي ({period}).")

    # 5. Equity roll-forward & reserve transfer check
    if eq.get("prior", {}).get("ending") is not None and eq.get("current", {}).get("opening") is not None:
        eq_prior_end = _to_finite_dec(eq["prior"]["ending"], "equity.prior.ending")
        eq_curr_open = _to_finite_dec(eq["current"]["opening"], "equity.current.opening")
        if eq_prior_end is not None and eq_curr_open is not None and abs(eq_prior_end - eq_curr_open) > tol:
            errors.append("عدم تطابق رصيد آخر الفترة السابقة مع رصيد أول الفترة الحالية في حقوق الملكية.")
    if eq.get("current", {}).get("reserve_transfer_sum") is not None:
        res_sum = _to_finite_dec(eq["current"]["reserve_transfer_sum"], "equity.current.reserve_transfer_sum")
        if res_sum is not None and abs(res_sum) > tol:
            errors.append("مجموع التحويل للاحتياطيات في صف 19 يجب أن يساوي صفراً أفقياً.")

    # 6. Mandatory & Conditional disclosures check
    notes_sheet = patched_sheets.get("قائمة الإيضاحات", {})
    if notes_sheet or audit_data.get("check_disclosures", False):
        missing_mand = [c for c in MANDATORY_DISCLOSURE_CELLS if not str(notes_sheet.get(c, "")).strip()]
        if missing_mand:
            warnings.append(f"إيضاحات إلزامية غير مُعبأة في قائمة الإيضاحات: {', '.join(missing_mand)}")
        for c in audit_data.get("required_conditional_notes", []):
            if not str(notes_sheet.get(c, "")).strip():
                warnings.append(f"إيضاح شرطي مطلوب غير مُعبأ: {c}")

    # 7. Negative cash sanity warning
    for period in ("current", "prior"):
        cash_val = bs.get(period, {}).get("cash")
        if cash_val is not None:
            cash_dec = _to_finite_dec(cash_val, f"balance_sheet.{period}.cash")
            if cash_dec is not None and cash_dec < -tol:
                warnings.append(f"تنبيه: رصيد النقد وما في حكمه سالب في المركز المالي ({period}): {cash_val}.")

    # 8. Kuwaiti Dinar (KWD) 3-decimal precision & formula-injection guard on patched cells
    for sname, cell_map in patched_sheets.items():
        if not isinstance(cell_map, dict):
            continue
        for cref, cval in cell_map.items():
            if isinstance(cval, float) and abs(round(cval, 3) - cval) > 1e-6:
                warnings.append(f"قيمة تتجاوز 3 منازل عشرية (فلس كويتي) في {sname}!{cref}: {cval}")
            elif isinstance(cval, str) and cval.lstrip().startswith(("=", "+", "@")):
                warnings.append(f"تنبيه (L0): قيمة نصية تبدأ برمز معادلة في {sname}!{cref} وسيتم تحييدها تلقائياً بفاصلة علوية.")

    # v36.7.0: Decimal 3-decimal KWD Balance Sheet & Net Profit cross-check
    def _to_dec(v: Any, label: str = "kwd_field") -> Optional[Decimal]:
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            errors.append(f"قيمة مالية غير صالحة ({label}): {v!r}.")
            return None
        try:
            d = Decimal(str(v).replace(",", "").strip())
            if not d.is_finite():
                errors.append(f"قيمة مالية غير منتهية NaN/Infinity ({label}): {v!r}.")
                return None
            return d.quantize(Decimal("0.001"))
        except (InvalidOperation, ValueError):
            errors.append(f"قيمة مالية غير رقمية ({label}): {v!r}.")
            return None

    ta = _to_dec(audit_data.get("total_assets"))
    tl = _to_dec(audit_data.get("total_liabilities"))
    te = _to_dec(audit_data.get("total_equity"))
    if ta is not None and tl is not None and te is not None:
        diff_bs = ta - (tl + te)
        if abs(diff_bs) >= Decimal("0.001"):
            errors.append(f"عدم توازن الميزانية العمومية (الأصول {ta} != الالتزامات {tl} + حقوق الملكية {te}؛ الفرق {diff_bs} د.ك).")

    np_is = _to_dec(audit_data.get("income_statement_net_profit"))
    np_eq = _to_dec(audit_data.get("equity_net_profit"))
    if np_is is not None and np_eq is not None:
        diff_np = np_is - np_eq
        if abs(diff_np) >= Decimal("0.001"):
            errors.append(f"عدم تطابق صافي الربح بين قائمة الدخل ({np_is} د.ك) وحقوق الملكية ({np_eq} د.ك)؛ الفرق {diff_np} د.ك.")

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}


def patch_qayd_xlsm(template_path: str, output_path: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    from pathlib import Path as _SymPath
    import sys as _sym_sys
    _sym_root = str(_SymPath(__file__).resolve().parents[1])
    if _sym_root not in _sym_sys.path:
        _sym_sys.path.insert(0, _sym_root)
    from portable_guard import reject_symlink_path
    try:
        reject_symlink_path(template_path)
        reject_symlink_path(output_path)
    except ValueError as _exc:
        return {"ok": False, "errors": [str(_exc)]}
    if os.path.lexists(output_path) or os.path.realpath(template_path) == os.path.realpath(output_path):
        return {"ok": False, "errors": ["Output already exists, is a symlink, or aliases template; choose a new path."]}
    from safe_publish import check_destination
    try:
        check_destination(output_path)
    except (FileExistsError, ValueError) as exc:
        return {"ok": False, "errors": [str(exc)]}
    sheets_spec: Dict[str, Dict[str, Any]] = spec.get("sheets", {})
    audit_spec: Dict[str, Any] = spec.get("audit", {})

    # Pre-patch financial reconciliation gate (errors ALWAYS block; allow_audit_warnings_only never bypasses errors)
    audit_res = audit_financials(audit_spec, sheets_spec)
    if not audit_res["ok"]:
        return {"ok": False, "stage": "pre_audit", "errors": audit_res["errors"], "warnings": audit_res["warnings"]}

    from pathlib import Path as _GuardPath
    import sys as _guard_sys
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in _guard_sys.path: _guard_sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout
    archive_layout(template_path)
    with zipfile.ZipFile(template_path, "r") as zin:
        orig_names = set(zin.namelist())
        has_vba = "xl/vbaProject.bin" in orig_names
        orig_sigs = sorted(n for n in orig_names if "vbaProjectSignature" in n)
        sheet_map = resolve_sheet_paths(zin)

        # Resolve target XML paths
        target_updates: Dict[str, Dict[str, Any]] = {}
        for sheet_name, cell_map in sheets_spec.items():
            if sheet_name not in sheet_map:
                return {"ok": False, "errors": [f"ورقة العمل '{sheet_name}' غير موجودة في القالب. المتاح: {list(sheet_map.keys())}"]}
            target_updates[sheet_map[sheet_name]] = cell_map

        # Read target sheet XMLs once and record x14:dataValidations presence
        orig_x14: Set[str] = set()
        sheet_bytes_cache: Dict[str, bytes] = {}
        for spath in target_updates:
            raw_sbytes = zin.read(spath)
            sheet_bytes_cache[spath] = raw_sbytes
            if b"dataValidations" in raw_sbytes:
                orig_x14.add(spath)

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        try:
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    if item.filename in target_updates:
                        data = _patch_sheet_xml(sheet_bytes_cache[item.filename], target_updates[item.filename], clear_formula_cache=True)
                    elif item.filename == "xl/workbook.xml":
                        data = _force_full_calc(zin.read(item.filename))
                    else:
                        data = zin.read(item.filename)
                    zout.writestr(item, data)
        except Exception as exc:
            _safe_rollback(output_path)
            return {"ok": False, "rolled_back": True, "errors": [f"فشل تعديل حزمة XML: {exc}"]}

    # Post-patch Output Verification Gate
    verify_errors: List[str] = []
    try:
        with zipfile.ZipFile(output_path, "r") as zchk:
            out_names = set(zchk.namelist())
            if has_vba and "xl/vbaProject.bin" not in out_names:
                verify_errors.append("فُقد ملف الماكرو xl/vbaProject.bin بعد التعديل.")
            for sig in orig_sigs:
                if sig not in out_names:
                    verify_errors.append(f"فُقد التوقيع الرقمي للماكرو: {sig}")
            for spath in target_updates:
                sbytes = zchk.read(spath)
                ET.fromstring(sbytes)
                if spath in orig_x14 and b"dataValidations" not in sbytes:
                    verify_errors.append(f"فُقدت قوائم التحقق x14:dataValidations في {spath}.")
            ET.fromstring(zchk.read("xl/workbook.xml"))
    except Exception as exc:
        verify_errors.append(f"فشل التحقق من حزمة XLSM الناتجة: {exc}")

    if verify_errors:
        _safe_rollback(output_path)
        return {"ok": False, "rolled_back": True, "errors": verify_errors}

    return {
        "ok": True,
        "output": output_path,
        "bytes": os.path.getsize(output_path),
        "vba_preserved": has_vba,
        "signatures_preserved": orig_sigs,
        "patched_sheets": list(sheets_spec.keys()),
        "warnings": audit_res["warnings"],
        "verified": True,
    }


def inspect_template(template_path: str) -> Dict[str, Any]:
    """List sheets, VBA/signature status, and validations sheet rules (read-only)."""
    from pathlib import Path as _GuardPath
    import sys as _guard_sys
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in _guard_sys.path:
        _guard_sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout, reject_symlink_path
    reject_symlink_path(template_path)
    archive_layout(template_path)
    with zipfile.ZipFile(template_path, "r") as zf:
        names = set(zf.namelist())
        smap = resolve_sheet_paths(zf)
        return {
            "ok": True,
            "sheets": smap,
            "has_vba": "xl/vbaProject.bin" in names,
            "signatures": sorted(n for n in names if "vbaProjectSignature" in n),
        }



def _extract_xlsm_sheet_cells(xlsm_path: str) -> Dict[str, Dict[str, str]]:
    """Read-only ZIP/XML extraction of cell values per sheet from a Qayd .xlsm workbook (never uses openpyxl)."""
    from pathlib import Path as _GuardPath
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in sys.path:
        sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout
    out: Dict[str, Dict[str, str]] = {}
    archive_layout(xlsm_path)
    with zipfile.ZipFile(xlsm_path, "r") as zf:
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        rels_xml = zf.read("xl/_rels/workbook.xml.rels").decode("utf-8", errors="replace")
        rid_to_target = dict(re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', rels_xml))
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_xml = zf.read("xl/sharedStrings.xml").decode("utf-8", errors="replace")
            for si in re.findall(r"<si[^>]*>(.*?)</si>", ss_xml, re.DOTALL):
                parts = re.findall(r"<t[^>]*>(.*?)</t>", si, re.DOTALL)
                shared_strings.append("".join(parts))

        for name, rid in re.findall(r'<sheet[^>]*name="([^"]+)"[^>]*r:id="(rId\d+)"', wb_xml):
            target = rid_to_target.get(rid, "")
            if not target:
                continue
            member = target if target.startswith("xl/") else f"xl/{target.lstrip('/')}"
            if member not in zf.namelist():
                continue
            s_xml = zf.read(member).decode("utf-8", errors="replace")
            cells: Dict[str, str] = {}
            for m in re.finditer(r'<c\b([^>]*)>(.*?)</c>', s_xml, re.DOTALL):
                attrs, inner = m.group(1), m.group(2)
                rm = re.search(r'r="([A-Z]+\d+)"', attrs)
                if not rm:
                    continue
                coord = rm.group(1)
                tm = re.search(r't="([^"]+)"', attrs)
                ctype = tm.group(1) if tm else ""
                if ctype == "inlineStr":
                    val = "".join(re.findall(r"<t[^>]*>(.*?)</t>", inner, re.DOTALL))
                else:
                    vm = re.search(r"<v[^>]*>(.*?)</v>", inner, re.DOTALL)
                    if not vm:
                        continue
                    raw_v = vm.group(1)
                    if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared_strings):
                        val = shared_strings[int(raw_v)]
                    else:
                        val = raw_v
                if val.strip():
                    cells[coord] = val.strip()
            out[name] = cells
    return out


def diff_qayd_xlsm(old_xlsm: str, new_xlsm: str) -> Dict[str, Any]:
    """Compare two Qayd XBRL .xlsm files cell-by-cell via ZIP/XML without modifying VBA/signatures."""
    from pathlib import Path as _GuardPath
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in sys.path:
        sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout, reject_symlink_path
    for _xp in (old_xlsm, new_xlsm):
        reject_symlink_path(_xp)
        archive_layout(_xp)
    old_data = _extract_xlsm_sheet_cells(old_xlsm)
    new_data = _extract_xlsm_sheet_cells(new_xlsm)
    all_sheets = sorted(set(old_data.keys()) | set(new_data.keys()))
    changed: List[Dict[str, str]] = []
    added: Dict[str, str] = {}
    removed: Dict[str, str] = {}
    unchanged = 0
    for sh in all_sheets:
        om = old_data.get(sh, {})
        nm = new_data.get(sh, {})
        for c in sorted(set(om.keys()) | set(nm.keys())):
            ov, nv = om.get(c), nm.get(c)
            key = f"{sh}!{c}"
            if ov is None and nv is not None:
                added[key] = nv
            elif nv is None and ov is not None:
                removed[key] = ov
            elif ov != nv:
                changed.append({"cell": key, "old": ov or "", "new": nv or ""})
            else:
                unchanged += 1
    return {
        "ok": True,
        "changed_count": len(changed),
        "added_count": len(added),
        "removed_count": len(removed),
        "unchanged_count": unchanged,
        "changed": changed,
        "added": added,
        "removed": removed,
        "summary_ar": f"مقارنة قيد XBRL: متغيّر {len(changed)} | مضاف {len(added)} | محذوف {len(removed)} | متطابق {unchanged}",
    }

def main() -> None:
    parser = argparse.ArgumentParser(description="SmartForms v6.9 MOCI Qayd XBRL ZIP/XML Patcher")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect XLSM sheet map & VBA signatures")
    p_ins.add_argument("--template", required=True)

    p_audit = sub.add_parser("audit", help="Run standalone cross-sheet financial & disclosure audit on Qayd JSON spec")
    p_audit.add_argument("--data", required=True, help="JSON spec with 'audit' and optional 'sheets'")
    p_audit.add_argument("--template", default=None, help="Optional XLSM template to verify sheet names exist")

    p_patch = sub.add_parser("patch", help="Patch XLSM via ZIP/XML & run financial/integrity audit")
    p_patch.add_argument("--template", required=True)
    p_patch.add_argument("--output", required=True)
    p_patch.add_argument("--data", required=True, help="JSON spec with 'sheets' and optional 'audit'")

    p_dq = sub.add_parser("diff-qayd", help="Compare two Qayd XBRL .xlsm files cell-by-cell via ZIP/XML")
    p_dq.add_argument("--old", required=True)
    p_dq.add_argument("--new", required=True)

    args = parser.parse_args()
    if args.cmd == "inspect":
        res = inspect_template(args.template)
    elif args.cmd == "diff-qayd":
        res = diff_qayd_xlsm(args.old, args.new)
    elif args.cmd == "audit":
        with open(args.data, "r", encoding="utf-8") as f:
            spec = json.load(f)
        audit_payload = spec.get("audit", spec) if isinstance(spec, dict) else {}
        sheets_payload = spec.get("sheets", {}) if isinstance(spec, dict) else {}
        res = audit_financials(audit_payload, sheets_payload)
        if args.template:
            ins = inspect_template(args.template)
            missing_sheets = [s for s in sheets_payload if s not in ins.get("sheets", {})]
            if missing_sheets:
                res["ok"] = False
                res["errors"].append(f"أوراق عمل غير موجودة في القالب: {', '.join(missing_sheets)}")
            res["template_sheets_checked"] = True
    else:
        with open(args.data, "r", encoding="utf-8") as f:
            spec = json.load(f)
        res = patch_qayd_xlsm(args.template, args.output, spec)

    print(json.dumps(res, ensure_ascii=False, separators=(",", ":") if args.compact else None, indent=None if args.compact else 2))
    sys.exit(0 if res.get("ok") else 2)


if __name__ == "__main__":
    main()
