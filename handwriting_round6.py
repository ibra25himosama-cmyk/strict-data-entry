"""Offline candidate-only handwriting recognition. One Western digit per crop.
Optional TrOCR-compatible local model for single text lines; no automatic downloads.
"""
from pathlib import Path
import hashlib, json, argparse, math
from io import BytesIO
import numpy as np
from npz_json_loader import load_npz as _load_npz
from PIL import Image, ImageOps

MAX_BYTES=20_000_000
MAX_PIXELS=12_000_000
MODEL=Path(__file__).with_name('handwriting_digits_round6.npz')

def read_image(path):
    p=Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size>MAX_BYTES:
        raise ValueError('Expected bounded local image')
    with p.open('rb') as f: raw=f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES: raise ValueError('Image byte limit')
    with Image.open(BytesIO(raw)) as im:
        if im.format not in ('PNG','JPEG','TIFF','BMP','WEBP') or im.width*im.height>MAX_PIXELS or getattr(im,'n_frames',1)!=1:
            raise ValueError('Unsupported or oversized single image')
        img=ImageOps.exif_transpose(im).convert('RGBA')
        bg=Image.new('RGBA',img.size,'white'); bg.alpha_composite(img)
        return bg.convert('RGB'),hashlib.sha256(raw).hexdigest()

def features(im):
    a=np.asarray(im.convert('L'),dtype=np.float32)
    if a.size>MAX_PIXELS or min(a.shape)<8: raise ValueError('Invalid crop size')
    # Dark ink on a light background only. Reject low contrast and uniform crops.
    background=float(np.percentile(a,90)); ink=np.maximum(background-a,0)
    peak=float(ink.max())
    if background<110 or peak<35: return None
    y,x=np.nonzero(ink>=max(15,.15*peak))
    if len(y)<5: return None
    box=ink[y.min():y.max()+1,x.min():x.max()+1]/peak
    if min(box.shape)<2 or max(box.shape)/min(box.shape)>5 or (box>.15).mean()>.92: return None
    out=Image.fromarray(np.uint8(np.clip(box*255,0,255))).resize((8,8),Image.Resampling.BILINEAR)
    return np.asarray(out,dtype=np.float64).reshape(64)/255

def load_model():
    with _load_npz(MODEL,allow_pickle=False) as z: m={k:z[k] for k in z.files}
    shapes={'w1':(64,64),'b1':(64,), 'w2':(64,10),'b2':(10,)}
    if set(m)!=set(shapes) or any(m[k].shape!=s or not np.isfinite(m[k]).all() for k,s in shapes.items()): raise ValueError('Invalid digit weights')
    return m

def classify(im,threshold=.8,model=None):
    if isinstance(threshold,bool) or not isinstance(threshold,(int,float)) or not math.isfinite(threshold) or not .5<=threshold<=1: raise ValueError('threshold must be 0.5–1')
    x=features(im)
    base={'candidate':None,'alternatives':[],'review_required':True,'score_calibrated':False,'scope':'single Western handwritten digit; pre-cropped','approved':False}
    if x is None: return dict(base,status='unreadable_crop')
    m=load_model() if model is None else model
    shapes={'w1':(64,64),'b1':(64,), 'w2':(64,10),'b2':(10,)}
    if not isinstance(m,dict) or set(m)!=set(shapes) or any(not isinstance(m[k],np.ndarray) or m[k].shape!=s or m[k].dtype.kind not in 'fiu' for k,s in shapes.items()):
        return dict(base,status='invalid_model_output')
    with np.errstate(over='ignore',invalid='ignore',divide='ignore'):
        hidden=x@m['w1']+m['b1']
        if not np.isfinite(hidden).all(): return dict(base,status='invalid_model_output')
        logits=np.maximum(hidden,0)@m['w2']+m['b2']
        if not np.isfinite(logits).all(): return dict(base,status='invalid_model_output')
        p=np.exp(logits-logits.max()); p/=p.sum()
    if not np.isfinite(p).all(): return dict(base,status='invalid_model_output')
    rank=np.argsort(-p)[:3]; alts=[{'digit':str(i),'model_score':float(p[i])} for i in rank]
    return dict(base,candidate=str(rank[0]) if p[rank[0]]>=threshold else None,alternatives=alts,status='candidate' if p[rank[0]]>=threshold else 'uncertain')

def recognize_digit(path,threshold=.8):
    im,sha=read_image(path); return dict(classify(im,threshold),source_sha256=sha)

def recognize_cells(path,boxes,threshold=.8):
    """Caller-supplied boxes, left-to-right order or explicit user order. No auto segmentation."""
    if not isinstance(boxes,(list,tuple)) or not 1<=len(boxes)<=64: raise ValueError('1–64 explicit digit boxes required')
    im,sha=read_image(path); seen=[]; items=[]; m=load_model()
    for box in boxes:
        if not isinstance(box,(list,tuple)) or len(box)!=4 or any(type(v) is not int for v in box): raise ValueError('Four integer box coordinates required')
        x,y,w,h=box
        if x<0 or y<0 or w<8 or h<8 or x+w>im.width or y+h>im.height: raise ValueError('Invalid box bounds')
        if any(x<a+c and a<x+w and y<b+d and b<y+h for a,b,c,d in seen): raise ValueError('Overlapping digit boxes')
        seen.append((x,y,w,h)); items.append(dict(classify(im.crop((x,y,x+w,y+h)),threshold,m),bbox_px=list(box)))
    return {'candidate':''.join(i['candidate'] for i in items) if all(i['candidate'] is not None for i in items) else None,'cells':items,'source_sha256':sha,'review_required':True,'approved':False}

def recognize_line(path,model_dir,language):
    """Optional, unvalidated adapter; local audited safetensors only. Language is caller-declared."""
    if language not in ('en','ar'): raise ValueError('Explicit language en or ar required')
    p=Path(model_dir)
    if not p.is_dir() or not (p/'config.json').is_file() or not any(p.glob('*.safetensors')):
        raise ValueError('Provide a trusted local compatible model directory with safetensors')
    im,sha=read_image(path)
    try:
        import torch
        from transformers import TrOCRProcessor, VisionEncoderDecoderModel
    except ImportError as exc: raise RuntimeError('Optional Transformers and Torch required; no text recognized') from exc
    processor=TrOCRProcessor.from_pretrained(str(p.resolve()),local_files_only=True,trust_remote_code=False)
    model=VisionEncoderDecoderModel.from_pretrained(str(p.resolve()),local_files_only=True,trust_remote_code=False,use_safetensors=True).eval()
    with torch.inference_mode():
        ids=model.generate(processor(images=im,return_tensors='pt').pixel_values,max_new_tokens=128,num_beams=1)
    text=processor.batch_decode(ids,skip_special_tokens=True)[0].strip()
    return {'text_candidate':text or None,'language_requested':language,'language_verified':False,'source_sha256':sha,'review_required':True,'approved':False,'confidence':None,'status':'unvalidated_local_model_candidate'}

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('image'); p.add_argument('--boxes-json'); p.add_argument('--threshold',type=float,default=.8); p.add_argument('--line-model'); p.add_argument('--language',choices=['ar','en']); a=p.parse_args()
    if a.line_model:
        if a.boxes_json or not a.language: p.error('line model requires language and no digit boxes')
        out=recognize_line(a.image,a.line_model,a.language)
    elif a.boxes_json: out=recognize_cells(a.image,json.loads(a.boxes_json),a.threshold)
    else: out=recognize_digit(a.image,a.threshold)
    print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
