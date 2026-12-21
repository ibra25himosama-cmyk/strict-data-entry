"""Opt-in line recovery using installed Tesseract language/script models."""
import statistics, unicodedata
from PIL import ImageOps

def norm(s):
    return ' '.join(unicodedata.normalize('NFC',s).replace('\u200f','').replace('\u200e','').split())

def line_regions(im):
    import numpy as np, cv2
    a=np.array(ImageOps.grayscale(im)); h,w=a.shape
    if min(h,w)<30: return []
    _,b=cv2.threshold(a,0,255,cv2.THRESH_BINARY_INV|cv2.THRESH_OTSU)
    active=np.flatnonzero((b>0).sum(axis=1)>=max(3,w*.003))
    if not len(active): return []
    groups=np.split(active,np.flatnonzero(np.diff(active)>max(7,round(h*.015)))+1)
    if not 2<=len(groups)<=16: return []
    boxes=[]
    for g in groups:
        y0,y1=int(g[0]),int(g[-1])+1
        if y1-y0<8 or y1-y0>h*.35: return []
        xs=np.flatnonzero((b[y0:y1]>0).any(axis=0))
        if len(xs)<12 or max(np.diff(xs),default=0)>max(40,(y1-y0)*2): return []
        pad=max(5,round((y1-y0)*.22)); boxes.append((max(0,int(xs[0])-pad),max(0,y0-pad),min(w,int(xs[-1])+1+pad),min(h,y1+pad)))
    if any(a[3]>b[1] for a,b in zip(boxes,boxes[1:])): return []
    return boxes

def recover_lines(im, base, lang, run, available):
    gray=ImageOps.grayscale(im); regions=line_regions(gray)
    meta={'applied':False,'regions':len(regions),'extra_passes':0,'reason':'layout_not_supported'}; base['deep_ocr']=meta
    if not regions: return base
    alternatives=[]; words=[]; disagreement=False
    for x0,y0,x1,y1 in regions:
        crop=gray.crop((x0,y0,x1,y1)); candidates=[]; models=[lang]
        if lang=='ara' and 'Arabic' in available: models.append('Arabic')
        elif lang=='ara+eng' and 'Arabic' in available: models.append('Arabic+eng')
        for model in models:
            for psm in (7,13):
                meta['extra_passes']+=1
                try: out=run(crop,model,psm)
                except RuntimeError: continue
                if out['text'].strip():
                    candidates.append((model,out))
                    if out['mean_word_confidence']>=75: break
        if not candidates: break
        model,chosen=max(candidates,key=lambda c:c[1]['mean_word_confidence']*min(1,len(norm(c[1]['text']))/5))
        disagreement |= len({norm(r['text']) for _,r in candidates})>1
        for word in chosen['words']:
            word=dict(word); x,y,w,h=word['bbox_px']; word['bbox_px']=[x+x0,y+y0,w,h]; words.append(word)
        alternatives.append({'text':chosen['text'],'model':model,'bbox_px':[x0,y0,x1-x0,y1-y0],'candidates':[{'model':m,'text':r['text'],'confidence':r['mean_word_confidence'],'psm':r['psm']} for m,r in candidates]})
    meta.update(line_candidates=alternatives,reason='incomplete_line_recovery'); base['passes']+=meta['extra_passes']
    if len(alternatives)!=len(regions):
        base['candidate_disagreement']=True
        return base
    text='\n'.join(a['text'] for a in alternatives); conf=round(statistics.mean(w['confidence'] for w in words),2) if words else 0
    oldlen=len(norm(base['text'])); newlen=len(norm(text)); complete_lines=sum(bool(s.strip()) for s in base['text'].splitlines())
    use=conf>=max(55,base['mean_word_confidence']-20) and ((complete_lines<len(regions) and newlen>oldlen*1.12) or (newlen>=oldlen*.95 and conf>base['mean_word_confidence']+8))
    meta.update(reason='selected_line_recovery' if use else 'retained_page_ocr',applied=use,alternative_confidence=conf,alternative_characters=newlen)
    base['candidate_disagreement']=base.get('candidate_disagreement',False) or disagreement or norm(text)!=norm(base['text'])
    if use:
        meta['original_page_text']=base['text']; base.update(text=text,words=words,mean_word_confidence=conf,variant='line_model_recovery',psm=None)
    return base
