"""Unified hardened portability & archive security policy (v8.2)."""
import datetime
import os
import re
import unicodedata
import zipfile
from pathlib import Path

_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
_ARABIC_DIACRITICS_TATWEEL_RE = re.compile(r"[\u0640\u064B-\u065F\u0670\u06D6-\u06ED]")
_ARABIC_PRES_FORMS_A_RE = re.compile(r"[\uFB50-\uFDFF]")
_ARABIC_PRES_FORMS_B_RE = re.compile(r"[\uFE70-\uFEFC]")
_FORBIDDEN_DASH_UNDERSCORE_RE = re.compile(r"[-_\u2010-\u2015\u2212\ufe58\ufe63\uff0d\uff3f]")
_FORBIDDEN_AR_WORDS = ("نموذج", "نماذج", "قالب", "قوالب")
_FORBIDDEN_EN_WORD_RE = re.compile(r"\b(?:templates?|forms?)\b", re.IGNORECASE)
_RESERVED_WIN_RE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])")
_UNSAFE_UNICODE_CATS = ("Cc", "Cf", "Cs", "Zl", "Zp")
_ENCODED_TRAVERSAL_RE = re.compile(r"%(?:2e|2f|5c)", re.IGNORECASE)


def require(c, msg):
    if not c:
        raise ValueError(msg)


def _check_chain_for_symlink(p: Path) -> bool:
    if p.is_symlink():
        return True
    for parent in p.parents:
        if parent.is_symlink():
            return True
    return False


def has_symlink_in_path(path) -> bool:
    """Return True if path itself or any ancestor directory (including logical $PWD / abspath) is a symlink."""
    p = Path(path)
    if _check_chain_for_symlink(p):
        return True
    if not p.is_absolute():
        abs_p = Path(os.path.abspath(str(p)))
        if _check_chain_for_symlink(abs_p):
            return True
        pwd = os.environ.get("PWD")
        if pwd and os.path.isabs(pwd):
            try:
                if os.path.samefile(pwd, os.getcwd()):
                    logical_p = Path(os.path.normpath(os.path.join(pwd, str(p))))
                    if _check_chain_for_symlink(logical_p):
                        return True
            except OSError:
                pass
    return False


def reject_symlink_path(path) -> Path:
    """Raise ValueError if path or any of its parent directories is a symlink."""
    p = Path(path)
    if has_symlink_in_path(p):
        raise ValueError("symlink path forbidden")
    return p


def _is_unsafe_path_char(c: str) -> bool:
    cat = unicodedata.category(c)
    if cat in _UNSAFE_UNICODE_CATS:
        return True
    if cat == "Zs" and c != " ":
        return True
    return c in '\\:<>"|?*'


def portable_path(name, directory=False):
    """Conservative cross-platform relative path; reject ambiguous/unsafe names, never rewrite."""
    require(type(name) is str and bool(name) and not name.startswith("/") and not name.startswith("~"), "unsafe path")
    raw = name[:-1] if directory and name.endswith("/") else name
    require(bool(raw) and not any(_is_unsafe_path_char(c) for c in raw), "unsafe path characters")
    require(not _ENCODED_TRAVERSAL_RE.search(raw), "unsafe percent-encoded path traversal")
    normalized = unicodedata.normalize("NFC", raw)

    def within(s, limit):
        return len(s.encode("utf-8")) <= limit and len(s.encode("utf-16-le")) <= limit * 2

    require(within(raw, 4095) and within(normalized, 4095), "path length limit")
    for p in raw.split("/"):
        require(within(p, 255) and within(unicodedata.normalize("NFC", p), 255), "path component length limit")
        require(p not in ("", ".", "..") and not p.startswith(" ") and not p.endswith((".", " ")), "unsafe path component")
        is_ooxml_root_rels = (not directory) and raw == "_rels/.rels" and p == ".rels"
        if not is_ooxml_root_rels:
            require(not p.startswith("."), "unsafe dotfile path component")
        if "." in p:
            base_before_ext = p.rsplit(".", 1)[0]
            require(
                (bool(base_before_ext) or is_ooxml_root_rels)
                and not base_before_ext.endswith((".", " ")),
                "unsafe path component stem",
            )
        stem = p.split(".", 1)[0].rstrip(" ").upper()
        require(not _RESERVED_WIN_RE.fullmatch(stem), "reserved device name")
    return normalized.casefold()


def _is_unsafe_member_name(name: str) -> bool:
    """Compatibility helper returning True if an archive member path is unsafe."""
    try:
        portable_path(name, directory=str(name).endswith("/"))
        return False
    except Exception:
        return True


def _is_symlink_info(info) -> bool:
    """Compatibility helper returning True if ZipInfo represents a symlink."""
    mode = (getattr(info, "external_attr", 0) >> 16) & 0o170000
    return mode == 0o120000


def validate_arabic_filename(name: str) -> dict:
    """Advisory validator for Arabic office filename policy."""
    if not isinstance(name, str):
        return {"ok": False, "filename": "", "stem": "", "issues": ["non_string_filename"]}
    raw_in = name
    issues = []
    if raw_in != raw_in.strip():
        issues.append("leading_or_trailing_whitespace")
    if any(unicodedata.category(c) in _UNSAFE_UNICODE_CATS for c in raw_in):
        issues.append("forbidden_control_or_bidi_chars")
    if any(unicodedata.category(c) == "Zs" and c != " " for c in raw_in):
        issues.append("forbidden_non_ascii_whitespace")
    stripped = raw_in.strip()
    p = Path(stripped)
    if p.name.startswith("."):
        issues.append("hidden_dotfile_forbidden")
    stem = p.stem
    if re.search(r'[<>:"/\\|?*]', stripped):
        issues.append("forbidden_filesystem_chars")
    if not stem or not stem.strip():
        issues.append("empty_stem")
    elif stem != stem.strip() or stem.endswith("."):
        issues.append("invalid_stem_whitespace_or_dot")
    if len(p.name.encode("utf-8")) > 255:
        issues.append("filename_too_long")
    if len(p.suffixes) > 1 and bool(re.fullmatch(r"\.[A-Za-z0-9]{2,8}", p.suffixes[-2])):
        issues.append("double_extension_forbidden")
    if "  " in stem or re.search(r"\s{2,}", stem):
        issues.append("consecutive_spaces_forbidden")
    def _validate_iso_date(m: re.Match) -> str:
        try:
            datetime.date.fromisoformat(m.group(0))
        except ValueError:
            if "invalid_iso_date" not in issues:
                issues.append("invalid_iso_date")
        return ""

    stem_without_iso_dates = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", _validate_iso_date, stem)
    if _FORBIDDEN_DASH_UNDERSCORE_RE.search(stem_without_iso_dates):
        issues.append("forbidden_hyphen_or_underscore")
    if "\u0640" in stem:
        issues.append("forbidden_tatweel")
    if _ARABIC_DIACRITICS_TATWEEL_RE.search(stem.replace("\u0640", "")):
        issues.append("forbidden_arabic_diacritics")
    if _ARABIC_PRES_FORMS_A_RE.search(stripped):
        issues.append("forbidden_arabic_presentation_forms_a")
    if _ARABIC_PRES_FORMS_B_RE.search(stripped):
        issues.append("forbidden_arabic_presentation_forms_b")
    if not _ARABIC_RE.search(stem):
        issues.append("missing_arabic_characters")
    low = _ARABIC_DIACRITICS_TATWEEL_RE.sub("", stem).translate(str.maketrans("أإآ", "ااا")).lower()
    for word in _FORBIDDEN_AR_WORDS:
        if word in low:
            issues.append(f"forbidden_template_word:{word}")
    for m in _FORBIDDEN_EN_WORD_RE.finditer(low):
        tag = f"forbidden_template_word:{m.group(0)}"
        if tag not in issues:
            issues.append(tag)
    return {"ok": len(issues) == 0, "filename": p.name, "stem": stem, "issues": issues}


class PortableTree:
    """Flat component index; bounded nodes, detects duplicate and file/directory conflicts."""
    def __init__(self, max_nodes=250000):
        if type(max_nodes) is not int or not 1 <= max_nodes <= 250000:
            raise ValueError("path node budget")
        self.nodes = {}
        self.max_nodes = max_nodes

    def add(self, name, directory=False):
        canonical = portable_path(name, directory)
        raw = name[:-1] if directory and name.endswith("/") else name
        parts = raw.split("/")
        keys = canonical.split("/")
        parent = 0
        for j, (spelling, key) in enumerate(zip(parts, keys)):
            last = j == len(parts) - 1
            lookup = (parent, key)
            node = self.nodes.get(lookup)
            if node is None:
                require(len(self.nodes) < self.max_nodes, "path node budget")
                node = [spelling, len(self.nodes) + 1, 0, False]
                self.nodes[lookup] = node
            require(node[0] == spelling, "colliding directory spelling")
            require(node[2] != 2, "duplicate or file ancestor conflict")
            if last:
                require(node[2] == 0, "duplicate path")
                if not directory:
                    require(not node[3], "file/directory conflict")
                    node[2] = 2
                else:
                    node[2] = 1
            else:
                node[3] = True
            parent = node[1]
        return canonical


def safe_read_zip_member(zf: zipfile.ZipFile, info_or_name, *, max_bytes=32 * 1024**2, max_ratio=100) -> bytes:
    """Stream-read a ZIP member with hard decompressed size and ratio caps (blocks spoofed Central Directory headers)."""
    info = zf.getinfo(info_or_name) if isinstance(info_or_name, str) else info_or_name
    require(not _is_unsafe_member_name(info.filename), "unsafe ZIP member name")
    require(not _is_symlink_info(info), "symlink ZIP member blocked")
    require(not (getattr(info, "flag_bits", 0) & 0x41), "encrypted ZIP member blocked")
    csize = int(getattr(info, "compress_size", 0) or 0)
    chunks = []
    actual = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            actual += len(chunk)
            require(actual <= max_bytes, "ZIP member decompressed size limit exceeded")
            if actual >= 1024 and (actual / max(csize, 1)) > max_ratio:
                raise ValueError("ZIP member actual compression ratio limit exceeded")
            chunks.append(chunk)
    require(actual == int(getattr(info, "file_size", actual)), "ZIP member declared size mismatch (spoofed header)")
    return b"".join(chunks)


def archive_layout(entries, *, max_entries=10000, max_total=256 * 1024**2, max_member=32 * 1024**2, max_ratio=100):
    """Validate ZIP metadata and (for file paths) stream-verify actual decompressed sizes to block spoofed-header zip bombs."""
    zf_handle = None
    if isinstance(entries, (str, os.PathLike)):
        zf_handle = zipfile.ZipFile(reject_symlink_path(entries))
        entries = zf_handle.infolist()
    try:
        require(len(entries) <= max_entries, "archive entry limit")
        tree = PortableTree()
        total = 0
        total_compressed = 0
        for i in entries:
            n = i.filename
            require(getattr(i, "orig_filename", n) == n, "truncated archive name")
            directory = i.is_dir()
            mode = (getattr(i, "external_attr", 0) >> 16) & 0o170000
            require(not (getattr(i, "flag_bits", 0) & 0x41), "encrypted ZIP member blocked")
            require(mode in (0, 0o100000, 0o040000), "unsafe ZIP member type")
            require(not (mode == 0o040000 and not directory or mode == 0o100000 and directory), "inconsistent ZIP member type")
            require(0 <= i.file_size <= max_member and (not directory or i.file_size == 0), "ZIP member size")
            csize = int(getattr(i, "compress_size", 0) or 0)
            if not directory and i.file_size > 0:
                require(csize > 0, "invalid ZIP compressed size")
            if not directory and i.file_size >= 1024 and (i.file_size / max(csize, 1)) > max_ratio:
                raise ValueError("ZIP compression ratio limit exceeded")
            total += i.file_size
            require(total <= max_total, "archive expansion limit")
            total_compressed += max(csize, 0)
            tree.add(n, directory)
        if total >= 4096 and (total / max(total_compressed, 1)) > max_ratio:
            raise ValueError("ZIP aggregate compression ratio limit exceeded")
        if zf_handle is not None:
            actual_total = 0
            for i in entries:
                if i.is_dir():
                    continue
                csize = int(getattr(i, "compress_size", 0) or 0)
                member_actual = 0
                with zf_handle.open(i, "r") as stream:
                    while True:
                        chunk = stream.read(65536)
                        if not chunk:
                            break
                        member_actual += len(chunk)
                        actual_total += len(chunk)
                        require(member_actual <= max_member, "ZIP member actual size limit exceeded")
                        require(actual_total <= max_total, "archive actual expansion limit exceeded")
                        if member_actual >= 1024 and (member_actual / max(csize, 1)) > max_ratio:
                            raise ValueError("ZIP actual compression ratio limit exceeded")
                require(member_actual == i.file_size, "ZIP spoofed Central Directory file_size detected")
            if actual_total >= 4096 and (actual_total / max(total_compressed, 1)) > max_ratio:
                raise ValueError("ZIP actual aggregate compression ratio limit exceeded")
        return total
    finally:
        if zf_handle is not None:
            zf_handle.close()


def safe_output_path(path, base_dir=None):
    """Validate that an output path (and all parent dirs) is not a symlink and stays within base_dir when provided."""
    if has_symlink_in_path(path):
        raise ValueError(f"Symlink path not allowed: {path}")
    p = reject_symlink_path(path)
    if base_dir is not None:
        reject_symlink_path(base_dir)
        base = Path(base_dir).resolve()
        rel = p.relative_to(base) if p.is_absolute() else p
        portable_path(rel.as_posix())
        resolved = (base / rel).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Path traversal detected: {p}")
    return p
