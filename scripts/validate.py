"""Local, non-destructive CSV quality checks; no external services."""
import argparse, csv, datetime, json, re, unicodedata
from pathlib import Path
import sys as _pg_sys
_pg_root = str(Path(__file__).resolve().parents[1])
if _pg_root not in _pg_sys.path:
    _pg_sys.path.insert(0, _pg_root)
import portable_guard
DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹','01234567890123456789')

_FORMULA_PREFIXES = ('=', '+', '-', '\u2212', '\u2795', '\u2796', '@', '|', '\t', '\r')

def _strip_leading_invisible_and_ws(text):
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace() or unicodedata.category(ch) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp', 'Zs'):
            i += 1
        else:
            break
    return text[i:]

_LINE_FORMULA_TRIGGERS = ('=', '+', '-', '\u2212', '\u2795', '\u2796', '@', '|')

def _is_formula_lead(ch: str, triggers) -> bool:
    return ch in triggers or unicodedata.normalize("NFKC", ch) in triggers


_UNICODE_LINE_BREAKS = ('\n', '\r', '\u2028', '\u2029', '\x85')


def safe_cell(s):
    if not isinstance(s, str) or not s:
        return s
    stripped = _strip_leading_invisible_and_ws(s)
    if s[0] in ('\t', '\r', '\n', '\u2028', '\u2029', '\x85') or (stripped and _is_formula_lead(stripped[0], _FORMULA_PREFIXES)):
        return "'" + s
    if any(ch in s for ch in _UNICODE_LINE_BREAKS):
        for line in re.split(r'[\r\n\u2028\u2029\x85]+', s)[1:]:
            line_stripped = _strip_leading_invisible_and_ws(line)
            if line_stripped and _is_formula_lead(line_stripped[0], _LINE_FORMULA_TRIGGERS):
                return "'" + s
    return s

INTENTIONAL_LIGATURES_A = frozenset({
    "\uFDF2",  # ﷲ
    "\uFDFA",  # ﷺ
    "\uFDFB",  # ﷻ
    "\uFDFD",  # ﷽
})

BIDI_CONTROL_CHARS = frozenset({
    "\u061C", "\u200E", "\u200F",
    "\u202A", "\u202B", "\u202C", "\u202D", "\u202E",
    "\u2066", "\u2067", "\u2068", "\u2069",
})


def inspect_arabic_hygiene(value):
    """Detect Arabic Presentation Forms-B, invisible BiDi controls, U+FFFD, and PUA chars while preserving intentional Forms-A."""
    s = str(value or "")
    pres_b = 0
    lam_alef = 0
    intentional_a = 0
    bidi = 0
    replacement_chars = 0
    pua_chars = 0
    for ch in s:
        cp = ord(ch)
        if ch in BIDI_CONTROL_CHARS:
            bidi += 1
        elif ch in INTENTIONAL_LIGATURES_A:
            intentional_a += 1
        elif 0xFE70 <= cp <= 0xFEFC:
            pres_b += 1
            if 0xFEF5 <= cp <= 0xFEFC:
                lam_alef += 1
        elif cp == 0xFFFD:
            replacement_chars += 1
        elif 0xE000 <= cp <= 0xF8FF:
            pua_chars += 1
    issues = []
    if pres_b > 0:
        issues.append("arabic_presentation_forms_b")
    if bidi > 0:
        issues.append("invisible_bidi_control")
    if replacement_chars > 0:
        issues.append("replacement_char_detected")
    if pua_chars > 0:
        issues.append("private_use_area_char")
    return {
        "clean": not issues,
        "presentation_forms_b_count": pres_b,
        "lam_alef_ligature_count": lam_alef,
        "intentional_ligatures_a_count": intentional_a,
        "bidi_control_count": bidi,
        "replacement_char_count": replacement_chars,
        "pua_char_count": pua_chars,
        "unsafe_to_autofix": pres_b > 0 and lam_alef > 0,
        "issues": issues,
    }


def strip_bidi_controls(value):
    """Remove the 12 invisible Unicode BiDi control characters without altering Arabic letters."""
    return "".join(ch for ch in str(value or "") if ch not in BIDI_CONTROL_CHARS)

def process(source, schema, output, report):
    raw_paths = [Path(p) for p in (source, output, report)]
    for rp in raw_paths:
        portable_guard.reject_symlink_path(rp)
    paths = [rp.resolve() for rp in raw_paths]
    if len(set(paths)) != 3 or any(p.exists() for p in paths[1:]):
        raise ValueError('Use distinct, new output and report paths')
    fields = schema['fields']; key = schema.get('unique_key', [])
    if not isinstance(fields, dict) or any(k not in fields for k in key):
        raise ValueError('Invalid schema or unique key')
    for r in fields.values():
        if 'pattern' in r: re.compile(r['pattern'])
    seen = {}; issues = []; rows = []; affected = set(); duplicates = 0; escaped = 0
    def issue(n, field, reason):
        issues.append({'line':n, 'field':field, 'reason':reason}); affected.add(n)
    with paths[0].open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, strict=True); headers = reader.fieldnames
        if not headers or len(set(headers)) != len(headers) or any(not h for h in headers) or not set(fields).issubset(headers):
            raise ValueError('Missing or duplicate headers')
        for row in reader:
            n = reader.line_num
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f'Malformed row ending at line {n}')
            for field, rule in fields.items():
                v = row[field]
                if rule.get('trim'): v = v.strip()
                if rule.get('digits'): v = v.translate(DIGITS)
                row[field] = v
                if not v.strip():
                    if rule.get('required'): issue(n,field,'missing')
                    continue
                hyg = inspect_arabic_hygiene(v)
                for h_issue in hyg['issues']: issue(n,field,h_issue)
                if rule.get('pattern') and not re.fullmatch(rule['pattern'],v): issue(n,field,'format')
                if rule.get('date_format'):
                    try:
                        d = datetime.datetime.strptime(v,rule['date_format'])
                        if d.strftime(rule['date_format']) != v: raise ValueError()
                    except ValueError: issue(n,field,'invalid_date')
                    else: row[field] = d.date().isoformat()
                if rule.get('kuwait_civil_id'):
                    v = v.translate(DIGITS)
                    row[field] = v
                    from scripts import validate_kuwait as _vk
                    if not _vk.validate_paci(v).get('valid'):
                        issue(n, field, 'invalid_kuwait_civil_id')
                if rule.get('iban'):
                    _ib = re.sub(r'\s+', '', v.translate(DIGITS).upper())
                    v = _ib
                    row[field] = _ib
                    from scripts import validate_kuwait as _vk
                    if _ib.startswith('KW'):
                        _iok = bool(_vk.validate_kuwait_iban(_ib).get('valid'))
                    else:
                        _iok = bool(re.fullmatch(r'[A-Z]{2}\d{2}[A-Z0-9]{11,30}', _ib))
                        if _iok:
                            _rearr = _ib[4:] + _ib[:4]
                            _num = ''.join(str(ord(c) - 55) if c.isalpha() else c for c in _rearr)
                            _iok = (int(_num) % 97 == 1)
                    if not _iok:
                        issue(n, field, 'invalid_iban')
            k = tuple(row[x] for x in key)
            if k and all(x.strip() for x in k):
                if k in seen:
                    duplicates += 1; issue(n,','.join(key),'duplicate'); issue(seen[k],','.join(key),'duplicate_group')
                else: seen[k] = n
            cleaned = {h:safe_cell(v) for h,v in row.items()}
            escaped += sum(cleaned[h] != row[h] for h in headers)
            rows.append(cleaned)
    result = {'rows':len(rows),'rows_with_issues':len(affected),'duplicate_occurrences':duplicates,'escaped_cells':escaped,'issues':issues}
    safe_headers = [safe_cell(h) for h in headers]
    if len(set(safe_headers)) != len(safe_headers):
        raise ValueError('Duplicate headers after formula neutralization')
    safe_rows = [{safe_cell(h): r[h] for h in headers} for r in rows]
    with paths[1].open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=safe_headers); w.writeheader(); w.writerows(safe_rows)
    with paths[1].open(encoding='utf-8-sig',newline='') as f:
        if list(csv.DictReader(f)) != safe_rows: raise IOError('Export verification failed')
    with paths[2].open('x',encoding='utf-8') as f: json.dump(result,f,ensure_ascii=False,indent=2)
    return result

if __name__ == '__main__':
    p=argparse.ArgumentParser(); p.add_argument('source'); p.add_argument('schema'); p.add_argument('output'); p.add_argument('report'); a=p.parse_args()
    _sp = portable_guard.reject_symlink_path(a.schema)
    schema=json.loads(_sp.read_text(encoding='utf-8'))
    print(json.dumps(process(a.source,schema,a.output,a.report),ensure_ascii=False))
