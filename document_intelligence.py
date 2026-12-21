"""Optional, local document extensions; extracted values are never verified identities."""
import re
from PIL import Image, ImageOps


def mrz_digit(value):
    return str(sum((int(c) if '0' <= c <= '9' else ord(c)-55 if 'A' <= c <= 'Z' else 0)*[7,3,1][i%3] for i,c in enumerate(value))%10)


def td3_candidates(text):
    lines=[re.sub(r'\s+', '', s) for s in text.splitlines()]
    result=[]
    for a,b in zip(lines,lines[1:]):
        if not re.fullmatch(r'P[A-Z<][A-Z<]{42}',a) or not re.fullmatch(r'[A-Z0-9<]{44}',b): continue
        if not re.fullmatch(r'[A-Z<]{3}',b[10:13]) or not b[13:19].isdigit() or not b[21:27].isdigit(): continue
        checks={k:mrz_digit(v)==d for k,v,d in [('document_number',b[:9],b[9]),('birth_date',b[13:19],b[19]),('expiry_date',b[21:27],b[27]),('composite',b[:10]+b[13:20]+b[21:43],b[43])]}
        checks['optional_data']=mrz_digit(b[28:42])==b[42] or (b[28:42]=='<'*14 and b[42]=='<')
        from datetime import date
        def possible_date(s):
            for century in (1900,2000):
                try: date(century+int(s[:2]),int(s[2:4]),int(s[4:6])); return True
                except ValueError: pass
            return False
        calendar_checks={'birth_date':possible_date(b[13:19]),'expiry_date':possible_date(b[21:27])}
        names=a[5:].split('<<',1)
        result.append({'format':'TD3','raw_lines':[a,b],'issuing_state':a[2:5], 'document_number':b[:9].rstrip('<'),'nationality':b[10:13], 'birth_yymmdd':b[13:19], 'expiry_yymmdd':b[21:27], 'sex_marker':b[20], 'surname':' '.join(names[0].split('<')).strip(), 'given_names':' '.join(names[1].split('<')).strip() if len(names)>1 else '', 'calendar_checks':calendar_checks,'calendar_pass':all(calendar_checks.values()),'checks':checks,'checksum_pass':all(checks.values()),'review_required':True})
    return result


def inverse_box(box, angle, size):
    x,y,w,h=box; W,H=size
    if angle==90: return [W-y-h,x,h,w]
    if angle==180: return [W-x-w,H-y-h,w,h]
    if angle==270: return [y,H-x-w,h,w]
    return box


def oriented_ocr(im, lang, threshold, adaptive, recognize, run_ocr):
    """Compare bounded right-angle alternatives. Preserve EXIF-oriented source coordinates."""
    im=ImageOps.exif_transpose(im)
    original=im.size
    if im.mode in ('RGBA','LA') or 'transparency' in im.info:
        fg=im.convert('RGBA'); bg=Image.new('RGBA',fg.size,'white'); bg.alpha_composite(fg); im=bg.convert('RGB')
    first=recognize(im,lang,threshold,adaptive)
    candidates=[(0,first)]
    # Always inspect the three alternatives when explicitly requested; confidence alone can miss inverted text.
    for angle in (90,180,270):
        trial=run_ocr(ImageOps.grayscale(im.rotate(angle,expand=True)),lang,6)
        candidates.append((angle,trial))
    def score(pair):
        r=pair[1]; n=len(re.sub(r'\W','',r['text']))
        return r['mean_word_confidence']*min(1,n/12) if n else 0
    angle,trial=max(candidates,key=score)
    if angle:
        # Do not replace a readable result for a marginal confidence difference.
        if score((angle,trial)) < score((0,first))+5: angle=0
    if angle:
        chosen=recognize(im.rotate(angle,expand=True),lang,threshold,adaptive)
        for word in chosen['words']: word['bbox_px']=inverse_box(word['bbox_px'],angle,original)
    else: chosen=first
    chosen['image_size']=list(original)
    chosen['coordinate_space']='EXIF-oriented image pixels'
    chosen['orientation_ccw_degrees']=angle
    chosen['orientation_candidates']=[{'ccw_degrees':a,'score':round(score((a,r)),2),'characters':len(r['text'])} for a,r in candidates]
    chosen['orientation_total_passes']=first['passes']+3+(chosen['passes'] if angle else 0)
    if angle: chosen['candidate_disagreement']=True
    return chosen


def qr_candidates(im):
    import cv2, numpy as np
    rgb=np.array(ImageOps.exif_transpose(im).convert('RGB'))
    det=cv2.QRCodeDetector(); ok, data, points, _=det.detectAndDecodeMulti(rgb)
    if not ok or points is None: return []
    return [{'text':s,'polygon_px':p.tolist(),'review_required':True} for s,p in zip(data,points) if s]


def grid_candidates(im, words, recover=None):
    """Detect ruled rectangular grids; assign OCR words by center. No inferred missing cells."""
    import cv2, numpy as np
    gray=np.array(ImageOps.grayscale(ImageOps.exif_transpose(im)))
    if min(gray.shape)<40: return []
    _,bw=cv2.threshold(gray,0,255,cv2.THRESH_BINARY_INV|cv2.THRESH_OTSU)
    h,w=bw.shape
    hor=cv2.morphologyEx(bw,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(max(15,w//12),1)))
    ver=cv2.morphologyEx(bw,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(15,h//12))))
    hor=cv2.morphologyEx(hor,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(3,3)))
    ver=cv2.morphologyEx(ver,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(3,3)))
    grid=cv2.bitwise_or(hor,ver)
    contours,_=cv2.findContours(grid,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    tables=[]
    recovery_count=0
    def centers(values):
        groups=[]
        for i in values:
            if not groups or i>groups[-1][-1]+1: groups.append([int(i)])
            else: groups[-1].append(int(i))
        return [round(sum(g)/len(g)) for g in groups]
    for c in contours:
        x,y,ww,hh=cv2.boundingRect(c)
        if ww<60 or hh<40: continue
        xs=[x+i for i in centers(np.flatnonzero((ver[y:y+hh,x:x+ww]>0).sum(axis=0)>=.7*hh))]
        ys=[y+i for i in centers(np.flatnonzero((hor[y:y+hh,x:x+ww]>0).sum(axis=1)>=.7*ww))]
        if len(xs)<3 or len(ys)<3 or len(xs)*len(ys)>2500: continue
        rows=[]
        non_empty=0
        for y0,y1 in zip(ys,ys[1:]):
            row=[]
            for x0,x1 in zip(xs,xs[1:]):
                tokens=[]
                for word in words:
                    a,b,cw,ch=word['bbox_px']
                    if x0<=a+cw/2<x1 and y0<=b+ch/2<y1: tokens.append(word['text'])
                source='page_ocr' if tokens else 'no_text_detected'
                if not tokens and recover is not None and recovery_count<16 and x1-x0>12 and y1-y0>12:
                    recovery_count+=1
                    crop=Image.fromarray(gray[y0+4:y1-4,x0+4:x1-4])
                    tokens=[word['text'] for word in recover(crop)['words']]
                    if tokens: source='cell_crop_ocr'
                cell_text=' '.join(tokens)
                if cell_text: non_empty+=1
                row.append({'text':cell_text,'bbox_px':[x0,y0,x1-x0,y1-y0],'source':source})
            rows.append(row)
        tables.append({
            'kind':'ruled_grid_candidate',
            'rows':rows,
            'row_count':len(rows),
            'col_count':len(xs)-1,
            'non_empty_cells':non_empty,
            'column_order':'left_to_right_geometry',
            'review_required':True,
        })
    return tables
