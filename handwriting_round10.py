"""Rotation-augmented Western-digit candidate model; human review always required."""
from pathlib import Path
import json
import numpy as np
from npz_json_loader import load_npz as _load_npz
try:
    from .handwriting_round6 import classify,read_image
except ImportError:
    from handwriting_round6 import classify,read_image

def load_model10():
    with _load_npz(Path(__file__).with_name('handwriting_digits_round10.npz'),allow_pickle=False) as z: m={k:z[k] for k in z.files}
    shapes={'w1':(64,96),'b1':(96,), 'w2':(96,10),'b2':(10,)}
    if set(m)!=set(shapes) or any(m[k].shape!=s or not np.isfinite(m[k]).all() for k,s in shapes.items()):raise ValueError('invalid weights')
    return m

def recognize_cells10(path,boxes):
    if not isinstance(boxes,(tuple,list)) or not 1<=len(boxes)<=64:raise ValueError('explicit boxes required')
    im,sha=read_image(path);seen=[]
    for box in boxes:
        if not isinstance(box,(tuple,list)) or len(box)!=4 or any(type(v) is not int for v in box):raise ValueError('invalid box')
        x,y,w,h=box
        if x<0 or y<0 or w<8 or h<8 or x+w>im.width or y+h>im.height:raise ValueError('invalid bounds')
        if any(x<a+c and a<x+w and y<b+d and b<y+h for a,b,c,d in seen):raise ValueError('overlap')
        seen.append((x,y,w,h))
    model=load_model10(); threshold=json.loads(Path(__file__).with_name('handwriting_metrics_round10.json').read_text())['threshold']
    cells=[dict(classify(im.crop((x,y,x+w,y+h)),threshold,model),bbox_px=[x,y,w,h]) for x,y,w,h in seen]
    return {'candidate':''.join(c['candidate'] for c in cells) if all(c['candidate'] is not None for c in cells) else None,'cells':cells,'source_sha256':sha,'review_required':True,'approved':False,'model':'round10','scope':'Western digits only; no word recognition'}
