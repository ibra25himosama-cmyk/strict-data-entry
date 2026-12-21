"""Local OCR integration API. No network requests; source files remain unchanged."""
import argparse, base64, hashlib, json, re, statistics, sys, math, subprocess
from datetime import date
from pathlib import Path
import portable_guard
from collections import defaultdict
from PIL import Image, ImageOps
import pytesseract
from document_intelligence import td3_candidates, oriented_ocr, qr_candidates, grid_candidates

from advanced import deskew_image, remap_geometry, labeled_fields, borderless_candidates, barcode_candidates

from deep_ocr import recover_lines
from arabic_text_integrity import (
    inspect_arabic_text_integrity,
    repair_visual_arabic,
    pdf_page_ocr_verdict,
)
from mrz_icao9303 import extract_mrz_candidates_from_text
from document_classifier import classify_document

MAX_BYTES = 100 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_PAGES = 50
DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
_CIVIL_ID_WEIGHTS = (2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
KUWAIT_BANK_CODES = {
    'NBOK': 'National Bank of Kuwait (NBK)',
    'KFHO': 'Kuwait Finance House (KFH)',
    'COMB': 'Commercial Bank of Kuwait (Al-Tijari)',
    'CBKU': 'Central Bank of Kuwait (CBK)',
    'GULB': 'Gulf Bank',
    'BBYN': 'Boubyan Bank',
    'BRGN': 'Burgan Bank',
    'ABKK': 'Al Ahli Bank of Kuwait (ABK)',
    'WRBA': 'Warba Bank',
    'KWIB': 'Kuwait International Bank (KIB)',
    'BKME': 'Ahli United Bank Kuwait (AUB)',
    'BBKU': 'Bank of Bahrain and Kuwait (BBK)',
    'CITI': 'Citibank Kuwait',
    'HSBC': 'HSBC Bank Middle East Kuwait',
    'MSHQ': 'Mashreq Bank Kuwait',
    'NBAD': 'First Abu Dhabi Bank (FAB Kuwait)',
    'QNBA': 'Qatar National Bank (QNB Kuwait)',
    'RJHI': 'Al Rajhi Bank Kuwait',
}
_CURRENCY_ALIASES = {
    'KWD': 'KWD', 'KD': 'KWD', 'د.ك': 'KWD', 'دينار كويتي': 'KWD',
    'SAR': 'SAR', 'ر.س': 'SAR',
    'AED': 'AED', 'د.إ': 'AED',
    'USD': 'USD', 'EUR': 'EUR',
}


def parse_page_spec(spec, total_pages: int):
    """Parse 1-based page specification (e.g. '1-3,5' or [1,3]) into sorted 1-based list."""
    if spec is None or spec == '':
        return list(range(1, total_pages + 1))
    selected = set()
    if isinstance(spec, str):
        for part in spec.split(','):
            tok = part.strip()
            if not tok:
                continue
            if '-' in tok:
                bounds = tok.split('-', 1)
                if len(bounds) != 2 or not bounds[0].strip().isdigit() or not bounds[1].strip().isdigit():
                    raise ValueError(f'Invalid page range token: {tok}')
                start, end = int(bounds[0].strip()), int(bounds[1].strip())
                if start < 1 or end < start or end > total_pages:
                    raise ValueError(f'Page range out of bounds (1..{total_pages}): {tok}')
                selected.update(range(start, end + 1))
            elif tok.isdigit():
                pg = int(tok)
                if pg < 1 or pg > total_pages:
                    raise ValueError(f'Page number out of bounds (1..{total_pages}): {pg}')
                selected.add(pg)
            else:
                raise ValueError(f'Invalid page token: {tok}')
    else:
        for item in spec:
            pg = int(item)
            if pg < 1 or pg > total_pages:
                raise ValueError(f'Page number out of bounds (1..{total_pages}): {pg}')
            selected.add(pg)
    if not selected:
        raise ValueError('Page specification resolved to zero pages')
    return sorted(selected)


def _text_fingerprint(text: str) -> str:
    norm = re.sub(r'\s+', ' ', (text or '').translate(DIGITS)).strip().lower()
    if not norm:
        return ''
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]


def _parse_iso_or_dmy_date(raw: str):
    norm = (raw or '').translate(DIGITS).strip()
    m = re.search(r'(?<!\d)((?:19|20)\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)', norm)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r'(?<!\d)(\d{1,2})[-/](\d{1,2})[-/]((?:19|20)\d{2})(?!\d)', norm)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def analyze_expiry_dates(pages, reference_date=None):
    """Advisory expiry diagnostics from MRZ and labeled expiry fields (never mutates source)."""
    if isinstance(reference_date, str) and reference_date.strip():
        ref = date.fromisoformat(reference_date.strip()[:10])
    elif isinstance(reference_date, date):
        ref = reference_date
    else:
        ref = date.today()
    expiry_label_re = re.compile(r'(?:expir|valid\s*(?:until|thru|to)|انتهاء|تنتهي|صالح\s+حتى)', re.I)
    findings = []
    seen = set()
    for pg in (pages or []):
        if not isinstance(pg, dict):
            continue
        pno = pg.get('page', 1)
        for mrz in (pg.get('mrz_icao9303_candidates') or []):
            iso = (mrz.get('fields') or {}).get('expiry_date_iso')
            d_obj = _parse_iso_or_dmy_date(iso) if iso else None
            if d_obj and ('mrz', d_obj.isoformat()) not in seen:
                seen.add(('mrz', d_obj.isoformat()))
                days = (d_obj - ref).days
                status = 'expired' if days < 0 else ('expiring_soon' if days <= 90 else 'valid')
                findings.append({
                    'page': pno,
                    'source': f"mrz_{str(mrz.get('format', 'icao')).lower()}",
                    'date_iso': d_obj.isoformat(),
                    'reference_date': ref.isoformat(),
                    'days_remaining': days,
                    'status': status,
                    'review_required': True,
                })
        for lf in (pg.get('labeled_fields') or []):
            lbl = str(lf.get('label') or lf.get('type') or '')
            val = str(lf.get('value') or lf.get('raw') or '')
            if expiry_label_re.search(lbl):
                d_obj = _parse_iso_or_dmy_date(val)
                if d_obj and ('labeled', d_obj.isoformat()) not in seen:
                    seen.add(('labeled', d_obj.isoformat()))
                    days = (d_obj - ref).days
                    status = 'expired' if days < 0 else ('expiring_soon' if days <= 90 else 'valid')
                    findings.append({
                        'page': pno,
                        'source': f'labeled_field:{lbl}',
                        'date_iso': d_obj.isoformat(),
                        'reference_date': ref.isoformat(),
                        'days_remaining': days,
                        'status': status,
                        'review_required': True,
                    })
    return findings


def redact_sensitive_text(text: str, extracted_fields=None):
    """Return a masked preview of sensitive identifiers without mutating original text."""
    src = text or ''
    items = extracted_fields if extracted_fields is not None else fields(src)
    sensitive_types = {
        'civil_id_candidate': 'CIVIL_ID',
        'iban_candidate': 'IBAN',
        'passport_candidate': 'PASSPORT',
        'email': 'EMAIL',
        'phone_candidate': 'PHONE',
        'residency_number_candidate': 'RESIDENCY',
        'unified_number_candidate': 'UNIFIED_NO',
    }
    spans = []
    for it in items:
        t = it.get('type')
        if t in sensitive_types and isinstance(it.get('span'), list) and len(it['span']) == 2:
            a, b = int(it['span'][0]), int(it['span'][1])
            if 0 <= a < b <= len(src):
                spans.append((a, b, sensitive_types[t], src[a:b]))
    # Sort descending by start to replace safely without offset drift; skip overlapping spans
    spans.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    filtered = []
    last_end = -1
    for sp in spans:
        if sp[0] >= last_end:
            filtered.append(sp)
            last_end = sp[1]
    out = src
    redacted_types = set()
    for a, b, tag, raw_val in reversed(filtered):
        tail = raw_val[-4:] if len(raw_val) > 4 else ''
        mask = f'[REDACTED:{tag}:****{tail}]' if tail else f'[REDACTED:{tag}]'
        out = out[:a] + mask + out[b:]
        redacted_types.add(tag)
    return {
        'redacted_text': out,
        'redaction_count': len(filtered),
        'redacted_types': sorted(redacted_types),
        'review_required': True,
        'execution_authorized': False,
    }


def parse_qr_payload(raw_data: str):
    """Parse QR payload strictly as untrusted data (ZATCA Base64 TLV, URL, JSON, or plain text)."""
    raw = (raw_data or '').strip()
    if not raw:
        return {'kind': 'empty', 'parsed': {}, 'do_not_fetch': True, 'review_required': True, 'execution_authorized': False}
    # 1. URL (data-only, never fetch)
    m_url = re.match(r'^(https?)://([^/\s]+)', raw, re.I)
    if m_url:
        return {
            'kind': 'url_data_only',
            'parsed': {'scheme': m_url.group(1).lower(), 'host': m_url.group(2).lower()},
            'do_not_fetch': True,
            'review_required': True,
            'execution_authorized': False,
        }
    # 2. JSON object
    if raw.startswith('{') and raw.endswith('}'):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return {'kind': 'json_payload', 'parsed': obj, 'do_not_fetch': True, 'review_required': True, 'execution_authorized': False}
        except ValueError:
            pass
    # 3. GCC / ZATCA Base64 TLV (Tags 1..5: Seller, VAT No, Timestamp, Total, VAT Total)
    if len(raw) >= 12 and re.fullmatch(r'[A-Za-z0-9+/=\s]+', raw):
        try:
            buf = base64.b64decode(raw, validate=True)
            pos = 0
            tlv = {}
            tag_names = {1: 'seller_name', 2: 'vat_number', 3: 'timestamp', 4: 'invoice_total', 5: 'vat_total'}
            while pos + 2 <= len(buf):
                tag = buf[pos]
                length = buf[pos + 1]
                pos += 2
                if tag == 0 or pos + length > len(buf):
                    tlv = {}
                    break
                val = buf[pos:pos + length]
                pos += length
                if tag in tag_names:
                    decoded = val.decode('utf-8')
                    if '\ufffd' in decoded:
                        tlv = {}
                        break
                    tlv[tag_names[tag]] = decoded
            if (
                pos == len(buf)
                and {'seller_name', 'vat_number'}.issubset(tlv.keys())
                and bool(tlv['seller_name'].strip())
                and bool(re.fullmatch(r'\d{10,15}', tlv['vat_number'].strip()))
            ):
                return {'kind': 'zatca_tlv_v1', 'parsed': tlv, 'do_not_fetch': True, 'review_required': True, 'execution_authorized': False}
        except Exception:
            pass
    return {'kind': 'plain_text', 'parsed': {'text': raw}, 'do_not_fetch': True, 'review_required': True, 'execution_authorized': False}


def analyze_script_profile(text: str):
    """Compute Arabic vs Latin character profile for extracted text."""
    src = text or ''
    ar = len(re.findall(r'[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]', src))
    lat = len(re.findall(r'[A-Za-z]', src))
    dig = len(re.findall(r'[0-9٠-٩۰-۹]', src))
    letters = ar + lat
    ar_ratio = round(ar / letters, 4) if letters else 0.0
    lat_ratio = round(lat / letters, 4) if letters else 0.0
    if letters == 0:
        dom = 'numeric_or_empty'
    elif ar_ratio >= 0.75:
        dom = 'ar'
    elif lat_ratio >= 0.75:
        dom = 'en'
    else:
        dom = 'ar+en'
    return {
        'arabic_chars': ar,
        'latin_chars': lat,
        'digit_chars': dig,
        'arabic_ratio': ar_ratio,
        'latin_ratio': lat_ratio,
        'dominant_script': dom,
    }


def _validate_kuwait_civil_id(value: str) -> str:
    value = str(value).strip().translate(DIGITS)
    if len(value) != 12 or not value.isdigit():
        return 'format_invalid'
    if value[0] not in ('2', '3'):
        return 'checksum_invalid'
    total = sum(int(value[i]) * _CIVIL_ID_WEIGHTS[i] for i in range(11))
    expected = 11 - (total % 11)
    if expected >= 10 or int(value[11]) != expected:
        return 'checksum_invalid'
    century = 1900 if value[0] == '2' else 2000
    try:
        dob = date(century + int(value[1:3]), int(value[3:5]), int(value[5:7]))
    except ValueError:
        return 'calendar_invalid'
    if dob > date.today():
        return 'calendar_invalid'
    return 'checksum_valid'


def _validate_iban(value: str) -> str:
    v = value.upper()
    if not re.fullmatch(r'[A-Z]{2}\d{2}[A-Z0-9]{11,30}', v):
        return 'format_invalid'
    rearranged = v[4:] + v[:4]
    n = ''.join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return 'checksum_valid' if int(n) % 97 == 1 else 'checksum_invalid'


def _validate_hijri_date(value: str) -> str:
    parts = re.split(r'[-/]', value)
    if len(parts) != 3 or len(set(re.findall(r'[-/]', value))) != 1:
        return 'calendar_invalid_or_other_order'
    try:
        if len(parts[0]) == 4:
            y, m, d = map(int, parts)
        else:
            d, m, y = map(int, parts)
        if 1300 <= y <= 1599 and 1 <= m <= 12 and 1 <= d <= 30:
            return 'hijri_range_valid'
    except ValueError:
        pass
    return 'calendar_invalid_or_other_order'


def fields(text):
    result = []
    patterns = {
        'email': r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b',
        'date_candidate': r'(?<!\d)(?:(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/](?:19|20)\d{2})(?!\d)',
        'hijri_date_candidate': r'(?<!\d)(?:1[345]\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]1[345]\d{2})(?!\d)',
        'civil_id_candidate': r'(?<!\d)\d{12}(?!\d)',
        'phone_candidate': r'(?<!\d)(?:\+(?:965|966|971|974|973|968)[ -]?\d{8,9}|[2569]\d{7})(?!\d)',
        'passport_candidate': r'(?:passport(?:\s*(?:no\.?|number))?|رقم\s+الجواز)\s*[:：]?\s*([A-Z0-9]{5,15})\b',
        'iban_candidate': r'(?<![A-Z0-9])[A-Z]{2}\d{2}[A-Z0-9]{11,30}(?![A-Z0-9])',
        'amount_candidate': r'(?:(?:KWD|KD|SAR|AED|USD|EUR|د\.ك|ر\.س|د\.إ)\s*([0-9]{1,3}(?:,[0-9]{3})*(?:[.,][0-9]{1,3})?|[0-9]+(?:[.,][0-9]{1,3})?)|([0-9]{1,3}(?:,[0-9]{3})*(?:[.,][0-9]{1,3})?|[0-9]+(?:[.,][0-9]{1,3})?)\s*(?:KWD|KD|SAR|AED|USD|EUR|د\.ك|ر\.س|د\.إ|دينار\s+كويتي))(?![\w.,])',
        'invoice_candidate': r'(?:invoice\s*(?:no\.?|number|#)|inv\s*#|رقم\s+الفاتورة|فاتورة\s+رقم)\s*[:：#]?\s*([A-Z0-9/-]{2,25})\b',
        'unified_number_candidate': r'(?:unified\s*(?:no\.?|number|id)|moi\s*ref(?:erence)?|الرقم\s+الموحد(?:\s+للمنشأة)?|رقم\s+المرجع)\s*[:：]?\s*(\d{8,12})\b',
        'residency_number_candidate': r'(?:residency\s*(?:no\.?|number|id)|iqama\s*(?:no\.?|number)|رقم\s+الإقامة)\s*[:：]?\s*([A-Z0-9/-]{5,20})\b',
        'license_number_candidate': r'(?:commercial\s+licen[cs]e|licen[cs]e\s*(?:no\.?|number)|رقم\s+(?:الرخصة|الترخيص))\s*[:：]?\s*([A-Z0-9/-]{3,25})\b',
        'commercial_reg_candidate': r'(?:commercial\s+reg(?:istration)?(?:\s*no\.?)?|cr\s*no\.?|(?:رقم\s+)?السجل\s+التجاري)\s*[:：]?\s*([A-Z0-9/-]{3,20})\b',
        'tax_id_candidate': r'(?:vat\s*(?:no\.?|number|id)|tax\s*(?:id|no\.?)|\btrn\b|الرقم\s+الضريبي|رقم\s+التسجيل\s+الضريبي)\s*[:：]?\s*([A-Z0-9]{8,20})\b',
        'reference_number_candidate': r'(?:ref(?:erence)?\s*(?:no\.?|#)|file\s*(?:no\.?|number)|رقم\s+(?:المعاملة|الملف|الكتاب|الإشارة))\s*[:：#]?\s*([A-Z0-9/-]{3,28})\b',
        'paci_number_candidate': r'(?:paci\s*(?:no\.?|number|id)|الرقم\s+الآلي(?:\s+للعنوان)?)\s*[:：#]?\s*(\d{7,9})\b',
    }
    normalized = text.translate(DIGITS)
    for kind, pattern in patterns.items():
        flags = re.I | (re.ASCII if kind == 'iban_candidate' else 0)
        for match in re.finditer(pattern, normalized, flags):
            extra = {}
            if kind == 'amount_candidate':
                grp = 1 if match.group(1) is not None else 2
                a, b = match.span(grp)
                norm_val = normalized[a:b].replace(',', '')
                full_m = re.sub(r'\s+', ' ', match.group(0)).strip()
                for alias, iso in _CURRENCY_ALIASES.items():
                    if alias.lower() in full_m.lower():
                        extra['currency'] = iso
                        break
            else:
                a, b = match.span(1 if match.lastindex else 0)
                norm_val = normalized[a:b]
            entry = {
                'type': kind,
                'raw': text[a:b],
                'normalized': norm_val,
                'span': [a, b],
                'status': 'unverified_candidate',
            }
            entry.update(extra)
            result.append(entry)
    for item in result:
        value = item['normalized']
        kind = item['type']
        item['validation'] = 'not_checked'
        if kind == 'date_candidate':
            parts = re.split(r'[-/]', value)
            try:
                if len(set(re.findall(r'[-/]', value))) != 1:
                    raise ValueError('mixed date separators')
                if len(parts[0]) == 4:
                    date(*map(int, parts))
                else:
                    date(int(parts[2]), int(parts[1]), int(parts[0]))
                item['validation'] = 'calendar_valid'
            except ValueError:
                item['validation'] = 'calendar_invalid_or_other_order'
        elif kind == 'hijri_date_candidate':
            item['validation'] = _validate_hijri_date(value)
        elif kind == 'iban_candidate':
            item['validation'] = _validate_iban(value)
            up = value.upper()
            if up.startswith('KW') and len(up) >= 8 and up[4:8] in KUWAIT_BANK_CODES:
                item['bank_hint'] = KUWAIT_BANK_CODES[up[4:8]]
        elif kind == 'civil_id_candidate':
            item['validation'] = _validate_kuwait_civil_id(value)
    return sorted(result, key=lambda x: (x['span'][0], x['type']))

def check_image(im):
    if im.width * im.height > MAX_PIXELS:
        raise ValueError('Image pixel limit exceeded')

def run_ocr(im, lang, psm):
    data = pytesseract.image_to_data(im, lang=lang, config=f'--oem 1 --psm {psm}', output_type=pytesseract.Output.DICT, timeout=35)
    lines = defaultdict(list); words=[]
    for i, token in enumerate(data['text']):
        token=token.strip(); score=float(data['conf'][i])
        if not token or score < 0: continue
        key=tuple(data[k][i] for k in ('block_num','par_num','line_num'))
        lines[key].append(token)
        words.append({'text':token,'confidence':round(score,2),'bbox_px':[data[k][i] for k in ('left','top','width','height')]})
    score=statistics.mean(w['confidence'] for w in words) if words else 0.0
    return {'text':'\n'.join(' '.join(x) for x in lines.values()),'words':words,'mean_word_confidence':round(score,2),'psm':psm}

def ocr_image(im, lang, threshold=75, adaptive=True):
    check_image(im)
    im=ImageOps.exif_transpose(im)
    if im.mode in ('RGBA','LA') or 'transparency' in im.info:
        fg=im.convert('RGBA'); bg=Image.new('RGBA',fg.size,'white'); bg.alpha_composite(fg); im=bg.convert('RGB')
    gray=ImageOps.grayscale(im)
    original=gray.size
    candidates=[]
    def attempt(img, psm, label):
        out=run_ocr(img,lang,psm)
        sx,sy=original[0]/img.width,original[1]/img.height
        for w in out['words']:
            x,y,width,height=w['bbox_px']
            w['bbox_px']=[round(x*sx),round(y*sy),round(width*sx),round(height*sy)]
        out['variant']=label; candidates.append(out)
    attempt(gray,3,'original')
    first=candidates[0]
    if adaptive and (first['mean_word_confidence']<threshold or not first['text'] or min(gray.size)<120):
        contrast=ImageOps.autocontrast(gray)
        attempt(contrast,6,'contrast')
        factor=min(3,max(1,900/max(gray.size)),(MAX_PIXELS/(gray.width*gray.height))**.5)
        if factor>1.1:
            scaled=contrast.resize((int(gray.width*factor),int(gray.height*factor)),Image.Resampling.LANCZOS)
            attempt(scaled,6,'upscaled')
        else:
            attempt(contrast,11,'sparse')
        best_so_far = max(candidates, key=lambda c: c['mean_word_confidence'] if c['text'] else -1.0)
        if (best_so_far['mean_word_confidence'] < threshold or not best_so_far['text']) and min(gray.size) >= 32:
            try:
                import cv2, numpy as np
                arr = np.array(gray)
                denoised = cv2.medianBlur(arr, 3)
                clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(denoised)
                attempt(Image.fromarray(clahe), 6, 'clahe_denoise')
                # Illumination / shadow normalization for photographed IDs and receipts
                bg_est = cv2.GaussianBlur(denoised, (0, 0), sigmaX=25, sigmaY=25)
                norm_bg = cv2.divide(denoised, np.maximum(bg_est, 1), scale=255)
                attempt(Image.fromarray(norm_bg), 6, 'background_normalized')
                ada = cv2.adaptiveThreshold(denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11)
                attempt(Image.fromarray(ada), 6, 'adaptive_binarized')
            except Exception:
                pass
    chosen=first
    for other in candidates[1:]:
        if other['text'] and (not chosen['text'] or (len(other['text']) >= .8*len(chosen['text']) and other['mean_word_confidence']>chosen['mean_word_confidence'])):
            chosen=other
    chosen.update(method='ocr', passes=len(candidates), coordinate_space='EXIF-oriented image pixels', image_size=list(original),
                  candidate_scores=[{'variant':c['variant'],'confidence':c['mean_word_confidence'],'characters':len(c['text'])} for c in candidates],
                  candidate_disagreement=len({re.sub(r'\s+',' ',c['text']).strip() for c in candidates if c['text']})>1)
    return chosen

def extract(path, lang='ara+eng', threshold=75, force_ocr=False, adaptive=True, *, auto_orient=False, tables=False, qr=False, deskew=False, borderless=False, barcode=False, deep=False, page_spec=None):
    """Return JSON-safe result, preserving text and reporting uncertainty per page."""
    p=Path(path)
    if portable_guard.has_symlink_in_path(p): raise ValueError('Symlink input is not allowed')
    if not p.is_file(): raise ValueError('Input must be a file')
    if p.stat().st_size>MAX_BYTES: raise ValueError('File size limit exceeded')
    if not re.fullmatch(r'[A-Za-z_]+(?:\+[A-Za-z_]+)*', lang): raise ValueError('Invalid language spec')
    if not math.isfinite(threshold) or not 0<=threshold<=100: raise ValueError('Invalid threshold')
    pages=[]
    available=set()
    if deep and 'ara' in lang.split('+'):
        try:
            listing=subprocess.run([pytesseract.pytesseract.tesseract_cmd,'--list-langs'],capture_output=True,text=True,timeout=5,check=True)
            available=set(listing.stdout.splitlines())
        except (OSError,subprocess.SubprocessError): pass
    def append(page, source_page=None):
        page['page']=source_page if source_page is not None else (len(pages)+1)
        page['fields']=fields(page['text'])
        page['labeled_fields']=labeled_fields(page['text'])
        page['review_required']=not page['text'].strip() or (page['method']=='ocr' and (page['mean_word_confidence']<threshold or any(w['confidence']<threshold for w in page['words']))) or bool(page['fields']) or page.get('candidate_disagreement',False)
        page['mrz_candidates']=td3_candidates(page['text'])
        page['mrz_icao9303_candidates']=extract_mrz_candidates_from_text(page['text'])
        page['arabic_integrity']=inspect_arabic_text_integrity(page['text'])
        if page['arabic_integrity']['needs_repair']:
            page['arabic_repair_suggestion']=repair_visual_arabic(
                page['text'],
                reorder_visual_runs=(page['arabic_integrity']['contamination_type'] != 'bidi_controls_only'),
            )
        if page['arabic_integrity']['needs_repair'] or page['labeled_fields'] or page.get('borderless_tables') or page.get('barcodes') or page.get('deskew',{}).get('applied') or page['mrz_candidates'] or page['mrz_icao9303_candidates'] or page.get('tables') or page.get('qr_codes') or page.get('orientation_ccw_degrees'):
            page['review_required']=True
        pages.append(page)
    def recognize(im):
        check_image(im)
        im=ImageOps.exif_transpose(im)
        original=im.size
        inverse=None
        if deskew: im,inverse,meta=deskew_image(im,MAX_PIXELS)
        out=oriented_ocr(im,lang,threshold,adaptive,ocr_image,run_ocr) if auto_orient else ocr_image(im,lang,threshold,adaptive)
        if deep and not out.get('orientation_ccw_degrees') and not tables and not borderless:
            out=recover_lines(im,out,lang,run_ocr,available)
        if tables: out['tables']=grid_candidates(im,out['words'],lambda crop:run_ocr(crop,lang,6))
        if qr:
            qrs = qr_candidates(im)
            for qitem in qrs:
                if isinstance(qitem, dict):
                    qitem['parsed_payload'] = parse_qr_payload(qitem.get('data') or qitem.get('text') or '')
            out['qr_codes'] = qrs
        if barcode: out['barcodes']=barcode_candidates(im)
        if borderless: out['borderless_tables']=borderless_candidates(out['words'])
        if deskew: out['deskew']=meta
        if inverse is not None: remap_geometry(out,inverse,original)
        return out
    if p.suffix.lower()=='.pdf':
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(p) as doc:
            if doc.needs_pass: raise ValueError('Encrypted PDF not supported without prior authorized unlock')
            if len(doc)>MAX_PAGES and not page_spec: raise ValueError('PDF page limit exceeded')
            selected_pages = parse_page_spec(page_spec, len(doc))
            if len(selected_pages)>MAX_PAGES: raise ValueError('PDF page limit exceeded')
            for pno in selected_pages:
                page = doc[pno - 1]
                native=page.get_text('text')
                has_imgs=bool(page.get_images(full=True))
                verdict=pdf_page_ocr_verdict(native, has_images=has_imgs)
                if verdict['verdict']=='native_clean' and not force_ocr and not qr and not barcode and not has_imgs:
                    native_words=[{'text':w[4],'confidence':None,'bbox_pt':[round(w[0],3),round(w[1],3),round(w[2]-w[0],3),round(w[3]-w[1],3)]} for w in page.get_text('words')]
                    native_out={'text':native,'method':'native_pdf','mean_word_confidence':None,'words':[], 'native_words':native_words,'native_coordinate_space':'unrotated PDF page points, top-left origin','passes':0,'pdf_page_verdict':verdict}
                    if tables:
                        native_out['tables']=[{'kind':'native_pdf_table_candidate','rows':t.extract(),'bbox_pt':list(t.bbox),'review_required':True} for t in page.find_tables().tables]
                    if borderless:
                        candidates=borderless_candidates([{'text':w['text'],'bbox_px':w['bbox_pt']} for w in native_words])
                        for t in candidates:
                            for row in t['rows']:
                                for cell in row: cell['bbox_pt']=cell.pop('bbox_px')
                        native_out['borderless_tables']=candidates
                    append(native_out, source_page=pno)
                else:
                    scale=min(300/72,(MAX_PIXELS/(max(1,page.rect.width*page.rect.height)))**.5*.99)
                    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale), colorspace=fitz.csRGB,alpha=False)
                    check_image(pix)
                    out=recognize(Image.frombytes('RGB',[pix.width,pix.height],pix.samples))
                    out['coordinate_space']='rendered PDF page pixels'; out['render_scale']=scale
                    out['pdf_page_verdict']=verdict
                    if native.strip(): out['native_text_alternative']=native
                    append(out, source_page=pno)
    else:
        with Image.open(p) as im:
            if im.format not in {'PNG','JPEG','TIFF','BMP','WEBP'}: raise ValueError('Unsupported image type')
            n_frames = getattr(im,'n_frames',1)
            if n_frames>MAX_PAGES and not page_spec: raise ValueError('Image frame limit exceeded')
            selected_frames = parse_page_spec(page_spec, n_frames)
            if len(selected_frames)>MAX_PAGES: raise ValueError('Image frame limit exceeded')
            for pno in selected_frames:
                im.seek(pno - 1); check_image(im); append(recognize(im), source_page=pno)

    full_text = '\n\f\n'.join(x['text'] for x in pages)
    all_fields = [f for pg in pages for f in pg.get('fields') or []]
    all_mrz = [m for pg in pages for m in (pg.get('mrz_icao9303_candidates') or pg.get('mrz_candidates') or [])]
    doc_cls = classify_document(full_text, fields=all_fields, mrz_candidates=all_mrz)
    file_sha256 = hashlib.sha256(p.read_bytes()).hexdigest()
    text_fp = _text_fingerprint(full_text)
    ocr_confs = [float(pg['mean_word_confidence']) for pg in pages if isinstance(pg.get('mean_word_confidence'), (int, float))]
    method_counts = {}
    for pg in pages:
        m = pg.get('method', 'unknown')
        method_counts[m] = method_counts.get(m, 0) + 1
    confidence_summary = {
        'mean_confidence': round(statistics.mean(ocr_confs), 2) if ocr_confs else None,
        'min_page_confidence': round(min(ocr_confs), 2) if ocr_confs else None,
        'low_confidence_pages': [pg['page'] for pg in pages if isinstance(pg.get('mean_word_confidence'), (int, float)) and pg['mean_word_confidence'] < threshold],
        'needs_arabic_repair_pages': [pg['page'] for pg in pages if pg.get('arabic_integrity', {}).get('needs_repair')],
        'method_counts': method_counts,
    }
    expiry_diag = analyze_expiry_dates(pages)
    script_prof = analyze_script_profile(full_text)
    return {
        'schema_version': '1.0',
        'engine_version': '8.13.0',
        'source_file': str(p),
        'file_sha256': file_sha256,
        'text_fingerprint': text_fp,
        'language': lang,
        'document_classification': doc_cls,
        'script_profile': script_prof,
        'confidence_summary': confidence_summary,
        'expiry_diagnostics': expiry_diag,
        'pages': pages,
        'text': full_text,
        'review_required': any(x['review_required'] for x in pages) or any(e['status'] != 'valid' for e in expiry_diag),
        'execution_authorized': False,
        'confidence_note': 'Engine scores are not calibrated accuracy; all critical fields require human review.',
    }


def to_data_entry_intake(ocr_result, source_file="", source_label="ocr"):
    """Convert ocr_core.extract() output (or single-page dict) into data-entry-master/intake/v1."""
    import hashlib
    if not isinstance(ocr_result, dict):
        raise ValueError("ocr_result must be a dict")
    canonical = json.dumps(ocr_result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    provenance_sha256 = hashlib.sha256(canonical).hexdigest()

    pages = ocr_result.get("pages")
    if not isinstance(pages, list):
        pages = [ocr_result]

    record = {}
    field_sources = {}
    warnings = []
    confidences = []
    all_fields = []
    all_mrz = []

    for page in pages:
        if not isinstance(page, dict):
            continue
        conf = page.get("mean_word_confidence")
        if isinstance(conf, (int, float)):
            confidences.append(float(conf))
        for item in page.get("fields") or []:
            if not isinstance(item, dict):
                continue
            all_fields.append(item)
            kind = str(item.get("type", "")).replace("_candidate", "").strip()
            val = str(item.get("normalized") or item.get("raw") or "").strip()
            if kind and val and kind not in record:
                record[kind] = val
                field_sources[kind] = source_label
                if item.get("validation") in ("checksum_invalid", "calendar_invalid", "calendar_invalid_or_other_order", "format_invalid"):
                    warnings.append(f"{kind}: {item['validation']}")
        for lf in page.get("labeled_fields") or []:
            if not isinstance(lf, dict):
                continue
            k = str(lf.get("label") or lf.get("type") or lf.get("key") or "").strip()
            v = str(lf.get("value") or lf.get("raw") or "").strip()
            if k and v and k not in record:
                record[k] = v
                field_sources[k] = source_label
        mrz_list = page.get("mrz_candidates") or []
        if mrz_list:
            all_mrz.extend(mrz_list)
            for mrz in mrz_list:
                if not isinstance(mrz, dict):
                    continue
                mrz_map = {
                    "passport_number": mrz.get("passport_number") or mrz.get("document_number"),
                    "nationality": mrz.get("nationality"),
                    "issuing_state": mrz.get("issuing_state"),
                    "birth_date": mrz.get("birth_date") or mrz.get("birth_yymmdd"),
                    "expiry_date": mrz.get("expiry_date") or mrz.get("expiry_yymmdd"),
                    "sex": mrz.get("sex") or mrz.get("sex_marker"),
                    "surname": mrz.get("surname"),
                    "given_names": mrz.get("given_names"),
                }
                for mk, mv in mrz_map.items():
                    if mv is not None and str(mv).strip():
                        record[mk] = str(mv).strip()
                        field_sources[mk] = "passport"
                if mrz.get("checksum_pass") is False:
                    warnings.append("MRZ checksum failed; manual verification required")
        else:
            icao_list = page.get("mrz_icao9303_candidates") or []
            all_mrz.extend(icao_list)
            for mrz in icao_list:
                if not isinstance(mrz, dict) or not mrz.get("fields"):
                    continue
                f = mrz["fields"]
                fmt = mrz.get("format", "MRZ")
                doc_src = "passport" if fmt == "TD3" else f"mrz_{fmt.lower()}"
                num_key = "passport_number" if fmt == "TD3" else "document_number"
                mrz_map = {
                    num_key: f.get("document_number"),
                    "nationality": f.get("nationality"),
                    "issuing_state": f.get("issuer"),
                    "birth_date": f.get("birth_date_iso") or f.get("birth_date_raw"),
                    "expiry_date": f.get("expiry_date_iso") or f.get("expiry_date_raw"),
                    "sex": f.get("sex"),
                    "surname": f.get("surname"),
                    "given_names": f.get("given_names"),
                }
                for mk, mv in mrz_map.items():
                    if mv is not None and str(mv).strip() and mk not in record:
                        record[mk] = str(mv).strip()
                        field_sources[mk] = doc_src
                if mrz.get("all_check_digits_valid") is False:
                    warnings.append(f"{fmt} MRZ checksum failed; manual verification required")
        for qr_item in page.get("qr_codes") or []:
            if isinstance(qr_item, dict) and (qr_item.get("data") or qr_item.get("text")) and "qr_data" not in record:
                record["qr_data"] = str(qr_item.get("data") or qr_item.get("text")).strip()
                field_sources["qr_data"] = source_label

    if confidences and min(confidences) < 75.0:
        warnings.append(f"Low OCR confidence ({min(confidences):.1f}); human review required")
    if ocr_result.get("review_required"):
        warnings.append("Source OCR flagged review_required=True")

    doc_cls = ocr_result.get("document_classification")
    if not isinstance(doc_cls, dict):
        doc_cls = classify_document(ocr_result.get("text", ""), fields=all_fields, mrz_candidates=all_mrz)

    return {
        "schema": "data-entry-master/intake/v1",
        "source_skill": "ocr-universal-core",
        "target_skill": "data-entry-master",
        "source_file": str(source_file or ocr_result.get("source_file", "")),
        "file_sha256": ocr_result.get("file_sha256", ""),
        "text_fingerprint": ocr_result.get("text_fingerprint") or _text_fingerprint(ocr_result.get("text", "")),
        "mean_confidence": round(statistics.mean(confidences), 2) if confidences else None,
        "expiry_diagnostics": ocr_result.get("expiry_diagnostics") or [],
        "document_type_candidate": doc_cls.get("document_type_candidate", "general_document"),
        "document_type_confidence": doc_cls.get("confidence_band", "low"),
        "provenance_sha256": provenance_sha256,
        "record": record,
        "field_sources": field_sources,
        "raw_text": ocr_result.get("text", ""),
        "page_count": len(pages),
        "warnings": sorted(set(warnings)),
        "review_required": True,
        "execution_authorized": False,
    }

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('input')
    ap.add_argument('--lang',default='ara+eng')
    ap.add_argument('--threshold',type=float,default=75)
    ap.add_argument('--force-ocr',action='store_true')
    ap.add_argument('--single-pass',action='store_true')
    ap.add_argument('--auto-orient',action='store_true')
    ap.add_argument('--tables',action='store_true')
    ap.add_argument('--qr',action='store_true')
    ap.add_argument('--deskew',action='store_true')
    ap.add_argument('--borderless',action='store_true')
    ap.add_argument('--barcode',action='store_true')
    ap.add_argument('--deep',action='store_true')
    ap.add_argument('--pages',default=None,help='Optional 1-based page range, e.g. 1-3,5')
    ap.add_argument('--preflight',action='store_true',help='Run read-only preflight before OCR')
    ap.add_argument('--to-data-entry',action='store_true')
    ap.add_argument('--export-json',help='Optional output JSON path')
    ap.add_argument('--export-csv',help='Optional output CSV path')
    ap.add_argument('--export-md',help='Optional output Markdown path')
    ap.add_argument('--export-xlsx',help='Optional output Excel (.xlsx) path')
    ap.add_argument('--export-docx',help='Optional output Word (.docx) path')
    ap.add_argument('--export-html',help='Optional output RTL HTML audit report path')
    ap.add_argument('--redact-preview',action='store_true',help='Attach masked PII preview without mutating raw text')
    a=ap.parse_args()
    try:
        pf = None
        if a.preflight:
            import ocr_preflight
            pf = ocr_preflight.preflight_file(a.input)
            if not pf['ok']:
                print(json.dumps(pf, ensure_ascii=False, indent=2), file=sys.stderr)
                return 1
        result=extract(a.input,a.lang,a.threshold,a.force_ocr,not a.single_pass,auto_orient=a.auto_orient,tables=a.tables,qr=a.qr,deskew=a.deskew,borderless=a.borderless,barcode=a.barcode,deep=a.deep,page_spec=a.pages)
        out = to_data_entry_intake(result, source_file=a.input) if a.to_data_entry else result
        if pf is not None:
            out['preflight'] = pf
        if a.redact_preview:
            out['redacted_preview'] = redact_sensitive_text(result.get('text', ''))
        if a.export_json or a.export_csv or a.export_md or a.export_xlsx or a.export_docx or a.export_html:
            import export_utils
            exports = []
            if a.export_json: exports.append(export_utils.export_to_json(out, a.export_json))
            if a.export_csv: exports.append(export_utils.export_to_csv(out, a.export_csv))
            if a.export_md: exports.append(export_utils.export_to_markdown(out, a.export_md))
            if a.export_xlsx: exports.append(export_utils.export_to_excel(result if not a.to_data_entry else out, a.export_xlsx))
            if a.export_docx: exports.append(export_utils.export_to_word(out, a.export_docx))
            if a.export_html: exports.append(export_utils.export_to_html(result if not a.to_data_entry else out, a.export_html))
            out['exports'] = exports
        print(json.dumps(out,ensure_ascii=False,indent=2))
    except Exception as exc:
        print(json.dumps({'error':type(exc).__name__,'message':str(exc)},ensure_ascii=False),file=sys.stderr); return 1
    return 0
if __name__=='__main__': raise SystemExit(main())
