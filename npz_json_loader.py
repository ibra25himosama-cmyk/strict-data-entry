"""Pure-JSON loader for converted .npz model weights."""
import base64, json, zlib
from pathlib import Path
import numpy as np

class NpzJsonArchive(dict):
    @property
    def files(self):
        return list(self.keys())
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False

def load_npz_dict(path):
    p = Path(path)
    jp = p.with_name(p.name + ".json")
    if jp.exists():
        data = json.loads(jp.read_text(encoding="utf-8"))
        out = NpzJsonArchive()
        for k, spec in data.items():
            raw = zlib.decompress(base64.b64decode(spec["z"]))
            arr = np.frombuffer(raw, dtype=np.dtype(spec["dtype"])).reshape(spec["shape"]).copy()
            out[k] = arr
        return out
    with np.load(p, allow_pickle=False) as z:
        return NpzJsonArchive({k: z[k] for k in z.files})

def load_npz(path, allow_pickle=False):
    return load_npz_dict(path)
