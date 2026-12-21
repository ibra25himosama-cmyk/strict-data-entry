"""Optional offline image-quality triage. No text inference and no automatic edits."""
from pathlib import Path
from functools import lru_cache
import numpy as np
from npz_json_loader import load_npz as _load_npz
from PIL import Image, ImageOps
ROOT=Path(__file__).resolve().parent
LABELS=('clear','blur','low_contrast','noise','blank')
def features(image):
    if image.width*image.height>20_000_000 or min(image.size)<8: raise ValueError('Invalid image dimensions')
    im=ImageOps.exif_transpose(image).convert('RGBA'); bg=Image.new('RGBA',im.size,'white'); bg.alpha_composite(im)
    a=np.asarray(bg.convert('L').resize((256,128)),dtype=np.float64)/255
    gx=np.diff(a,axis=1); gy=np.diff(a,axis=0); lap=4*a[1:-1,1:-1]-a[:-2,1:-1]-a[2:,1:-1]-a[1:-1,:-2]-a[1:-1,2:]
    p=np.percentile(a,[1,5,25,50,75,95,99]); return np.array([*p,a.mean(),a.std(),(a<.5).mean(),np.mean(abs(gx)),np.mean(abs(gy)),np.mean(gx**2),np.mean(gy**2),np.std(lap),np.mean(abs(lap)),np.mean(abs(gx)>.1),np.mean(abs(gy)>.1)],dtype=float)
@lru_cache(maxsize=1)
def load():
    with _load_npz(ROOT/'quality_round4.npz',allow_pickle=False) as m: d={k:m[k] for k in m.files}
    shapes={'mean':(18,),'scale':(18,),'w1':(18,24),'b1':(24,),'w2':(24,5),'b2':(5,)}
    if set(d)!=set(shapes) or any(d[k].shape!=s or not np.isfinite(d[k]).all() for k,s in shapes.items()) or np.any(d['scale']<=0):raise ValueError('Invalid model')
    return d
def assess(image):
    x=features(image);m=load();h=np.maximum((x-m['mean'])/m['scale']@m['w1']+m['b1'],0);z=h@m['w2']+m['b2'];e=np.exp(z-z.max());p=e/e.sum();i=int(np.argmax(p));
    if not np.isfinite(p).all(): raise ValueError('Invalid scores')
    actions={'clear':'standard OCR, verify text','blur':'consider rescanning at higher focus','low_contrast':'consider contrast adjustment','noise':'consider rescanning or denoising','blank':'check whether document page is intentionally blank'}
    return {'candidate':LABELS[i],'score':float(p[i]),'scores_calibrated':False,'recommendation':actions[LABELS[i]],'human_review_required':True,'text_modified':False}
