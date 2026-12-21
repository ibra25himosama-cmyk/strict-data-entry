"""Optional document enhancement. All extracted structured data are candidates."""
import re, math
from statistics import median
from PIL import Image, ImageOps


def deskew_image(im, max_pixels=20_000_000):
    """Estimate small rotation by projection profiles, then apply bounded affine transform."""
    import cv2, numpy as np
    im=ImageOps.exif_transpose(im)
    if im.mode in ('RGBA','LA') or 'transparency' in im.info:
        fg=im.convert('RGBA'); bg=Image.new('RGBA',fg.size,'white'); bg.alpha_composite(fg); im=bg
    im=im.convert('RGB'); w,h=im.size
    small=ImageOps.grayscale(im); small.thumbnail((1000,1000))
    a=np.array(small); _,ink=cv2.threshold(a,0,255,cv2.THRESH_BINARY_INV|cv2.THRESH_OTSU)
    H,W=ink.shape; meta={'ccw_degrees':0.0,'relative_gain':0.0,'applied':False}
    if min(W,H)<40 or np.count_nonzero(ink)<100 or np.count_nonzero(ink)>.5*W*H: return im,None,meta
    def score(angle):
        m=cv2.getRotationMatrix2D((W/2,H/2),angle,1)
        r=cv2.warpAffine(ink,m,(W,H),flags=cv2.INTER_NEAREST)>0
        # Horizontal OR vertical projection permits right-angle orientation correction later.
        return max(float(np.var(r.mean(axis=0))),float(np.var(r.mean(axis=1))))
    base=score(0); coarse=max(range(-12,13,2),key=score)
    angle=max([x/2 for x in range(max(-24,2*coarse-4),min(24,2*coarse+4)+1)],key=score)
    gain=(score(angle)-base)/max(base,1e-12); meta['relative_gain']=round(gain,4)
    if abs(angle)<1 or gain<.12: return im,None,meta
    theta=math.radians(angle); nw=math.ceil(w*abs(math.cos(theta))+h*abs(math.sin(theta))); nh=math.ceil(h*abs(math.cos(theta))+w*abs(math.sin(theta)))
    if nw*nh>max_pixels: meta['skipped']='pixel_limit'; return im,None,meta
    m=cv2.getRotationMatrix2D((w/2,h/2),angle,1); m[:,2]+=[(nw-w)/2,(nh-h)/2]
    corrected=cv2.warpAffine(np.array(im),m,(nw,nh),borderValue=(255,255,255),flags=cv2.INTER_CUBIC)
    meta.update(ccw_degrees=angle,applied=True)
    return Image.fromarray(corrected),cv2.invertAffineTransform(m),meta


def remap_geometry(out, inverse, size):
    """Convert corrected-frame rectangles/polygons to original bounding coordinates."""
    import numpy as np
    W,H=size
    def point(p):
        x,y=inverse @ np.array([*p,1]); return [round(float(max(0,min(W,x))),3),round(float(max(0,min(H,y))),3)]
    def visit(obj):
        if isinstance(obj,list):
            for v in obj: visit(v)
        elif isinstance(obj,dict):
            for k,v in list(obj.items()):
                if k=='bbox_px':
                    x,y,w,h=v; ps=[point(p) for p in [(x,y),(x+w,y),(x,y+h),(x+w,y+h)]]
                    a,b=math.floor(min(p[0] for p in ps)),math.floor(min(p[1] for p in ps)); c,d=math.ceil(max(p[0] for p in ps)),math.ceil(max(p[1] for p in ps))
                    obj[k]=[a,b,c-a,d-b]
                elif k=='polygon_px': obj[k]=[point(p) for p in v]
                else: visit(v)
    visit(out); out['image_size']=list(size); out['coordinate_space']='EXIF-oriented image pixels'


def labeled_fields(text):
    labels={
        'full_name':r'full\s+name|name|الاسم\s+الكامل|الاسم',
        'nationality':r'nationality|الجنسية',
        'birth_date':r'date\s+of\s+birth|birth\s+date|تاريخ\s+الميلاد',
        'issue_date':r'issue\s+date|date\s+of\s+issue|تاريخ\s+الإصدار',
        'expiry_date':r'expiry\s+date|expiration\s+date|تاريخ\s+الانتهاء',
        'civil_id':r'civil\s+id(?:\s+number)?|الرقم\s+المدني',
        'automatic_number':r'automatic\s+number|الرقم\s+الآلي',
        'unified_number':r'unified\s+(?:no\.?|number|id)|الرقم\s+الموحد(?:\s+للمنشأة)?',
        'residency_number':r'residency\s+(?:no\.?|number)|iqama\s+(?:no\.?|number)|رقم\s+الإقامة',
        'passport_number':r'passport\s+(?:no\.?|number)|رقم\s+الجواز',
        'license_number':r'(?:commercial\s+)?licen[cs]e\s+(?:no\.?|number)|رقم\s+(?:الرخصة|الترخيص)',
        'commercial_registration':r'commercial\s+reg(?:istration)?(?:\s+no\.?)?|(?:رقم\s+)?السجل\s+التجاري',
        'sponsor_name':r'sponsor(?:\s+name)?|employer|اسم\s+الكفيل|الكفيل|صاحب\s+العمل',
        'profession':r'profession|occupation|job\s+title|المهنة|المسمى\s+الوظيفي',
        'invoice_number':r'invoice\s+(?:no\.?|number)|رقم\s+الفاتورة',
        'vendor_name':r'vendor(?:\s+name)?|supplier(?:\s+name)?|merchant|اسم\s+المورد|المورد',
        'total_amount':r'grand\s+total|total\s+amount|net\s+amount|total|المبلغ\s+الإجمالي|الإجمالي|المجموع|الصافي',
        'tax_amount':r'vat(?:\s+amount)?|tax(?:\s+amount)?|ضريبة\s+القيمة\s+المضافة|الضريبة',
        'iban':r'iban|الآيبان|رقم\s+الحساب\s+المصرفي\s+الدولي',
        'address':r'address|العنوان',
        'company_name':r'company\s+name|اسم\s+الشركة',
    }
    result=[]
    for key,label in labels.items():
        for m in re.finditer(r'(?im)^[ \t]*(?:'+label+r')[ \t]*[:：][ \t]*([^\r\n\f]{1,160})$',text):
            raw=m.group(1).strip(); start=m.start(1)+len(m.group(1))-len(m.group(1).lstrip())
            if raw: result.append({'type':key,'raw':raw,'span':[start,start+len(raw)],'source':'explicit_line_label','review_required':True})
    return sorted(result,key=lambda r:r['span'][0])


def borderless_candidates(words):
    """Conservative geometric candidate: >=3 rows, >=2 consistently aligned groups."""
    if not words or len(words)>5000: return []
    height=median(max(1,w['bbox_px'][3]) for w in words); rows=[]
    for word in sorted(words,key=lambda w:(w['bbox_px'][1]+w['bbox_px'][3]/2,w['bbox_px'][0])):
        x,y,w,h=word['bbox_px']; cy=y+h/2
        if not rows or abs(cy-rows[-1][0])>.65*height: rows.append((cy,[word]))
        else: rows[-1][1].append(word)
    grouped=[]
    for cy,row in rows:
        cells=[]
        for word in sorted(row,key=lambda w:w['bbox_px'][0]):
            x,y,w,h=word['bbox_px']
            if not cells or x-cells[-1][-1]['bbox_px'][0]-cells[-1][-1]['bbox_px'][2]>2.0*height: cells.append([word])
            else: cells[-1].append(word)
        grouped.append((cy,cells))
    blocks=[]; active=[]
    def flush():
        if len(active)<3: return
        out=[]
        for cy,cells in active:
            row=[]
            for cell in cells:
                boxes=[w['bbox_px'] for w in cell]; x=min(b[0] for b in boxes); y=min(b[1] for b in boxes); r=max(b[0]+b[2] for b in boxes); b=max(b[1]+b[3] for b in boxes)
                row.append({'text':' '.join(w['text'] for w in cell),'bbox_px':[x,y,r-x,b-y],'source':'aligned_words'})
            out.append(row)
        blocks.append({'kind':'borderless_alignment_candidate','rows':out,'column_order':'left_to_right_geometry','review_required':True})
    for cy,cells in grouped:
        if not 2<=len(cells)<=12: flush(); active=[]; continue
        if active:
            prev=active[-1]; anchors=active[0][1]
            if cy-prev[0]>4*height or len(cells)!=len(anchors) or any(abs(a[0]['bbox_px'][0]-b[0]['bbox_px'][0])>height for a,b in zip(cells,anchors)):
                flush(); active=[]
        active.append((cy,cells))
    flush(); return blocks


def barcode_candidates(im):
    import cv2, numpy as np
    if not hasattr(cv2,'barcode_BarcodeDetector'): raise RuntimeError('OpenCV barcode detector unavailable')
    detector=cv2.barcode_BarcodeDetector()
    ok,decoded,types,points=detector.detectAndDecodeWithType(np.array(ImageOps.exif_transpose(im).convert('RGB')))
    result=[] if not ok or points is None else [{'text':v,'symbology':t,'polygon_px':p.tolist(),'review_required':True,'decoder':'opencv'} for v,t,p in zip(decoded,types,points) if v]
    if result: return result
    try:
        from pyzbar.pyzbar import decode
    except (ImportError,OSError): return []
    return [{'text':v.data.decode('utf-8',errors='replace'),'symbology':v.type,'polygon_px':[[p.x,p.y] for p in v.polygon],'review_required':True,'decoder':'zbar'} for v in decode(ImageOps.exif_transpose(im).convert('L')) if v.type!='QRCODE']
