"""Exclusive publication for completed local output files."""
import os, tempfile
from pathlib import Path

import sys as _sp_sys
_sp_root = str(Path(__file__).resolve().parents[1])
if _sp_root not in _sp_sys.path:
    _sp_sys.path.insert(0, _sp_root)
import portable_guard as _pg

def check_destination(path):
    if _pg.has_symlink_in_path(path): raise ValueError("Symlink output parent")
    dst=Path(path).absolute()
    if os.path.lexists(dst): raise FileExistsError(str(dst))
    if _pg.has_symlink_in_path(dst): raise ValueError("Symlink output parent")
    return dst

def publish(path, writer):
    dst=check_destination(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".publish-stage-",dir=dst.parent) as td:
        staged=Path(td)/dst.name
        writer(staged)
        if not staged.is_file() or staged.is_symlink() or staged.stat().st_size == 0: raise ValueError("Invalid output")
        with staged.open("rb") as f: os.fsync(f.fileno())
        os.link(staged,dst)
    return path
