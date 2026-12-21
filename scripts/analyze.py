"""
Data Analysis Script using DuckDB.

Analyzes Excel (.xlsx/.xls) and CSV files using DuckDB's in-process SQL engine.
Supports schema inspection, SQL queries, statistical summaries, and result export.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import glob
import sqlite3
import statistics
import hashlib
import json
import logging
import math
import os
import re
import unicodedata
import shutil
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import sys as _pg_sys
_pg_root = str(Path(__file__).resolve().parents[1])
if _pg_root not in _pg_sys.path:
    _pg_sys.path.insert(0, _pg_root)
import portable_guard  # noqa: F401

logger = logging.getLogger(__name__)

try:
    import duckdb
except ImportError:
    duckdb = None  # type: ignore[assignment]


def _require_duckdb():
    if duckdb is None:
        raise RuntimeError(
            "duckdb is unavailable in the current Python environment. "
            "Use scripts/profile.py or scripts/clean.py (pandas-based) as an offline fallback, "
            "or install duckdb in a prepared environment with: python -m pip install duckdb openpyxl"
        )
    return duckdb

def _require_openpyxl():
    try:
        import openpyxl
        return openpyxl
    except ImportError:
        raise RuntimeError(
            "Missing openpyxl (required for .xlsx files). "
            "Prepare this Python environment with: python -m pip install duckdb openpyxl"
        ) from None

# Cache directory for persistent DuckDB databases
CACHE_DIR = os.path.join(tempfile.gettempdir(), ".data-analysis-cache")



_FORBIDDEN_SQL_TOKENS_RE = re.compile(
    r"\b("
    r"COPY|ATTACH|DETACH|INSTALL|LOAD|PRAGMA|SET|CALL|CREATE|DROP|ALTER|RECURSIVE|"
    r"INSERT|UPDATE|DELETE|TRUNCATE|MERGE|EXPORT|IMPORT|CHECKPOINT|VACUUM|"
    r"read_[a-z0-9_]+|from_csv|from_parquet|from_json|from_csv_auto|"
    r"[a-z0-9_]+_scan|sniff_[a-z0-9_]+|pragma_[a-z0-9_]+|"
    r"duckdb_[a-z0-9_]+|sqlite_[a-z0-9_]+|parquet_[a-z0-9_]+|"
    r"st_read|glob|getenv|getvariable|which_secret|query|query_table|"
    r"current_setting|current_database|current_schema|current_catalog|version|pivot|unpivot|httpfs"
    r"|information_schema|pg_catalog|pg_tables|lateral|postgres_attach|mysql_attach|http_get|load_extension"
    r"|st_read_meta|iceberg_\w+|delta_\w+|excel_\w+|csv_auto"
    r"|http_post|http_head|http_put|http_request|http_delete"
    r"|current_schemas|current_query|pg_class|pg_namespace|pg_views|pg_attribute|list_resize)\b",
    re.IGNORECASE,
)


def _validate_readonly_sql(sql: str) -> None:
    """Reject non-read-only SQL statements, multi-statements, and file/network functions."""
    def _lex_sql_strip_comments_and_strings(sql: str) -> str:
        """Single-pass SQL lexer that accurately tracks strings, quoted identifiers, and comments.

        Replaces line/block comments with a single space and single-quoted string literals
        with '' while preserving double-quoted identifiers and rejecting unclosed literals/comments
        and dollar-quoted strings.
        """
        out: list[str] = []
        i = 0
        n = len(sql)
        while i < n:
            ch = sql[i]
            # Line comment: -- ...

            if ch == "-" and i + 1 < n and sql[i + 1] == "-":
                i += 2
                while i < n and sql[i] != "\n":
                    i += 1
                out.append(" ")
                continue
            # Block comment: /* ... */ (supports nesting as in DuckDB/PostgreSQL)
            if ch == "/" and i + 1 < n and sql[i + 1] == "*":
                prev_is_ident = i > 0 and (sql[i - 1].isalnum() or sql[i - 1] == "_")
                depth = 1
                i += 2
                while i < n and depth > 0:
                    if sql[i] == "/" and i + 1 < n and sql[i + 1] == "*":
                        depth += 1
                        i += 2
                    elif sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                        depth -= 1
                        i += 2
                    else:
                        i += 1
                if depth != 0:
                    raise ValueError("Unclosed SQL block comment.")
                # Reject block comments (including consecutive comments) splitting identifier tokens
                j = i
                while j + 1 < n and sql[j] == "/" and sql[j + 1] == "*":
                    d2 = 1
                    j += 2
                    while j < n and d2 > 0:
                        if sql[j] == "/" and j + 1 < n and sql[j + 1] == "*":
                            d2 += 1
                            j += 2
                        elif sql[j] == "*" and j + 1 < n and sql[j + 1] == "/":
                            d2 -= 1
                            j += 2
                        else:
                            j += 1
                    if d2 != 0:
                        raise ValueError("Unclosed SQL block comment.")
                if prev_is_ident and j < n and (sql[j].isalnum() or sql[j] == "_"):
                    raise ValueError("SQL block comments splitting identifier tokens are blocked in read-only analysis mode.")
                out.append(" ")
                continue
            # Block prefixed string literals (E'...', B'...', X'...', N'...', U&'...') to prevent escape/replacement-scan bypasses
            if (
                ch in ("U", "u")
                and i + 2 < n
                and sql[i + 1] == "&"
                and sql[i + 2] == "'"
                and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))
            ):
                raise ValueError(
                    f"Prefixed SQL string literal ({ch}&'...') is blocked in read-only analysis mode."
                )
            if (
                ch in ("E", "e", "B", "b", "X", "x", "N", "n")
                and i + 1 < n
                and sql[i + 1] == "'"
                and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))
            ):
                raise ValueError(
                    f"Prefixed SQL string literal ({ch}'...') is blocked in read-only analysis mode."
                )
            # Single-quoted string literal ('...' with '' escapes)
            if ch == "'":
                i += 1
                closed = False
                while i < n:
                    if sql[i] == "'":
                        if i + 1 < n and sql[i + 1] == "'":
                            i += 2
                            continue
                        i += 1
                        closed = True
                        break
                    i += 1
                if not closed:
                    raise ValueError("Unclosed SQL string literal.")
                out.append("''")
                continue
            # Double-quoted identifier ("..." with "" escapes)
            if ch == '"':
                start = i
                i += 1
                closed = False
                while i < n:
                    if sql[i] == '"':
                        if i + 1 < n and sql[i + 1] == '"':
                            i += 2
                            continue
                        i += 1
                        closed = True
                        break
                    i += 1
                if not closed:
                    raise ValueError("Unclosed SQL quoted identifier.")
                out.append(sql[start:i])
                continue
            # Backtick-quoted identifiers/paths (`...`) blocked to prevent DuckDB/MySQL file-path bypass
            if ch == "`":
                raise ValueError("Backtick-quoted SQL identifiers/paths are blocked in read-only analysis mode.")
            # Dollar-quoted string ($tag$...$tag$ or $$...$$)
            if ch == "$":
                m = re.match(r"\$[A-Za-z0-9_]*\$", sql[i:])
                if m:
                    raise ValueError("Dollar-quoted SQL strings are blocked in read-only analysis mode.")
            out.append(ch)
            i += 1
        return "".join(out)

    if not isinstance(sql, str):
        raise ValueError("SQL query must be a string.")
    no_literals = _lex_sql_strip_comments_and_strings(sql).strip()
    if not no_literals:
        raise ValueError("SQL query is empty.")
    # Reject ANY semicolon before optional single trailing semicolon
    body = no_literals[:-1].rstrip() if no_literals.endswith(";") else no_literals
    if ";" in body:
        raise ValueError("Multiple SQL statements are not allowed.")
    # Block DuckDB replacement-scan file paths in FROM/JOIN/USING and SUMMARIZE/DESCRIBE/SHOW/EXPLAIN
    _FILE_PATH_IDENT_RE = r'(?:[\x27\[`]|"[^"]*(?:[/\\]|\.(?:csv|tsv|parquet|ipc|arrow|avro|orc|feather|json|jsonl|ndjson|xlsx|xls|db|duckdb|sqlite|txt|env|xml|ini|conf|key|pem|log|yaml|yml|gz|zst|bz2|xz))[^"]*")'

    def _has_from_comma_file_scan(sql_body: str) -> bool:
        clause_stop_re = re.compile(
            r"(?:WHERE|GROUP|ORDER|HAVING|LIMIT|UNION|EXCEPT|INTERSECT|QUALIFY|WINDOW)\b",
            re.IGNORECASE,
        )
        comma_file_re = re.compile(r",\s*(?:\(\s*)*" + _FILE_PATH_IDENT_RE, re.IGNORECASE)
        table_kw = {"from", "join", "using", "cross", "inner", "left", "right", "full", "outer", "natural"}
        n_len = len(sql_body)
        for m in re.finditer(r"\bFROM\b", sql_body, re.IGNORECASE):
            i = m.end()
            stack: list[str] = []
            while i < n_len:
                ch = sql_body[i]
                if ch == '"':
                    i += 1
                    while i < n_len:
                        if sql_body[i] == '"':
                            if i + 1 < n_len and sql_body[i + 1] == '"':
                                i += 2
                                continue
                            i += 1
                            break
                        i += 1
                    continue
                if ch == "(":
                    j = i - 1
                    while j >= 0 and sql_body[j].isspace():
                        j -= 1
                    if j < m.end() or sql_body[j] in (",", "("):
                        stack.append("table")
                    else:
                        end_tok = j + 1
                        while j >= 0 and (sql_body[j].isalnum() or sql_body[j] == "_"):
                            j -= 1
                        prev_tok = sql_body[j + 1 : end_tok].lower()
                        stack.append("table" if prev_tok in table_kw else "expr")
                    i += 1
                    continue
                if ch == ")":
                    if not stack:
                        break
                    stack.pop()
                    i += 1
                    continue
                if not stack:
                    if ch == ";":
                        break
                    if (i == 0 or not (sql_body[i - 1].isalnum() or sql_body[i - 1] == "_")) and clause_stop_re.match(sql_body, i):
                        break
                if ch == "," and (not stack or stack[-1] == "table"):
                    if comma_file_re.match(sql_body, i):
                        return True
                i += 1
        return False

    def _max_nested_replace_depth(sql_body: str) -> int:
        max_depth = 0
        cur_depth = 0
        stack: list[bool] = []
        i = 0
        n_len = len(sql_body)
        while i < n_len:
            ch = sql_body[i]
            if ch == '"':
                i += 1
                while i < n_len:
                    if sql_body[i] == '"':
                        if i + 1 < n_len and sql_body[i + 1] == '"':
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                continue
            if ch == "(":
                j = i - 1
                while j >= 0 and sql_body[j].isspace():
                    j -= 1
                end_tok = j + 1
                while j >= 0 and (sql_body[j].isalnum() or sql_body[j] == "_"):
                    j -= 1
                tok = sql_body[j + 1 : end_tok].lower()
                is_rep = tok in ("replace", "regexp_replace")
                stack.append(is_rep)
                if is_rep:
                    cur_depth += 1
                    if cur_depth > max_depth:
                        max_depth = cur_depth
                i += 1
                continue
            if ch == ")":
                if stack and stack.pop():
                    cur_depth -= 1
                i += 1
                continue
            i += 1
        return max_depth

    def _strip_comments_preserve_strings(raw_sql: str) -> str:
        """Strip SQL line/block comments while preserving single-quoted strings and double-quoted identifiers."""
        out: list[str] = []
        i = 0
        n_len = len(raw_sql)
        while i < n_len:
            ch = raw_sql[i]
            if ch == "-" and i + 1 < n_len and raw_sql[i + 1] == "-":
                i += 2
                while i < n_len and raw_sql[i] != "\n":
                    i += 1
                out.append(" ")
                continue
            if ch == "/" and i + 1 < n_len and raw_sql[i + 1] == "*":
                depth = 1
                i += 2
                while i < n_len and depth > 0:
                    if raw_sql[i] == "/" and i + 1 < n_len and raw_sql[i + 1] == "*":
                        depth += 1
                        i += 2
                    elif raw_sql[i] == "*" and i + 1 < n_len and raw_sql[i + 1] == "/":
                        depth -= 1
                        i += 2
                    else:
                        i += 1
                out.append(" ")
                continue
            if ch == "'":
                start = i
                i += 1
                while i < n_len:
                    if raw_sql[i] == "'":
                        if i + 1 < n_len and raw_sql[i + 1] == "'":
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                out.append(raw_sql[start:i])
                continue
            if ch == '"':
                start = i
                i += 1
                while i < n_len:
                    if raw_sql[i] == '"':
                        if i + 1 < n_len and raw_sql[i + 1] == '"':
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                out.append(raw_sql[start:i])
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    def _mask_double_quoted_identifiers(sql_body: str) -> str:
        """Replace non-callable double-quoted identifiers with a safe placeholder to avoid false-positive keyword blocks."""
        out: list[str] = []
        i = 0
        n_len = len(sql_body)
        while i < n_len:
            if sql_body[i] == '"':
                start = i
                i += 1
                while i < n_len:
                    if sql_body[i] == '"':
                        if i + 1 < n_len and sql_body[i + 1] == '"':
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                j = i
                while j < n_len and sql_body[j].isspace():
                    j += 1
                if j < n_len and sql_body[j] == "(":
                    out.append(sql_body[start:i])
                else:
                    out.append('"_qident_"')
                continue
            out.append(sql_body[i])
            i += 1
        return "".join(out)

    def _check_like_glob_guards(raw_sql: str) -> None:
        """Inspect LIKE/ILIKE/GLOB patterns on comment-stripped SQL, blocking parenthesized bypasses, dynamic ||, and excessive wildcards."""
        no_comments = _strip_comments_preserve_strings(raw_sql)
        n_len = len(no_comments)
        i = 0
        kw_re = re.compile(r"\b(?:I?LIKE|GLOB)\b", re.IGNORECASE)
        clause_end_re = re.compile(
            r"\b(?:AND|OR|ESCAPE|WHERE|GROUP|ORDER|HAVING|LIMIT|OFFSET|UNION|EXCEPT|INTERSECT|QUALIFY|WINDOW|WHEN|THEN|ELSE|END|FROM|JOIN|ON|USING)\b",
            re.IGNORECASE,
        )
        while i < n_len:
            ch = no_comments[i]
            if ch == "'":
                i += 1
                while i < n_len:
                    if no_comments[i] == "'":
                        if i + 1 < n_len and no_comments[i + 1] == "'":
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                continue
            if ch == '"':
                i += 1
                while i < n_len:
                    if no_comments[i] == '"':
                        if i + 1 < n_len and no_comments[i + 1] == '"':
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                continue
            if (i == 0 or not (no_comments[i - 1].isalnum() or no_comments[i - 1] == "_")) and kw_re.match(no_comments, i):
                m_kw = kw_re.match(no_comments, i)
                pos = m_kw.end()
                while pos < n_len and no_comments[pos].isspace():
                    pos += 1
                # Inspect the RHS expression up to clause boundary or unbalanced ')'
                paren_depth = 0
                scan = pos
                literals_found: list[str] = []
                saw_concat = False
                while scan < n_len:
                    c = no_comments[scan]
                    if c == "'":
                        s_start = scan + 1
                        scan += 1
                        while scan < n_len:
                            if no_comments[scan] == "'":
                                if scan + 1 < n_len and no_comments[scan + 1] == "'":
                                    scan += 2
                                    continue
                                literals_found.append(no_comments[s_start:scan].replace("''", "'"))
                                scan += 1
                                break
                            scan += 1
                        continue
                    if c == '"':
                        scan += 1
                        while scan < n_len:
                            if no_comments[scan] == '"':
                                if scan + 1 < n_len and no_comments[scan + 1] == '"':
                                    scan += 2
                                    continue
                                scan += 1
                                break
                            scan += 1
                        continue
                    if c == "(":
                        paren_depth += 1
                        scan += 1
                        continue
                    if c == ")":
                        if paren_depth == 0:
                            break
                        paren_depth -= 1
                        scan += 1
                        continue
                    if c == "|" and scan + 1 < n_len and no_comments[scan + 1] == "|":
                        saw_concat = True
                        scan += 2
                        continue
                    if paren_depth == 0:
                        if c in (",", ";"):
                            break
                        if (scan == 0 or not (no_comments[scan - 1].isalnum() or no_comments[scan - 1] == "_")) and clause_end_re.match(no_comments, scan):
                            break
                    scan += 1
                if saw_concat:
                    raise ValueError("Dynamic LIKE/GLOB concatenation (||) is blocked to prevent backtracking DoS.")
                for _pat in literals_found:
                    if _pat.count("%") >= 4 or _pat.count("*") >= 4:
                        raise ValueError("Excessive LIKE/GLOB wildcards are blocked to prevent backtracking DoS.")
                i = scan
                continue
            i += 1

    body_no_qident = _mask_double_quoted_identifiers(body)
    if (
        re.search(r"\b(?:FROM|JOIN|USING)\s*(?:\(\s*)*" + _FILE_PATH_IDENT_RE, body, re.IGNORECASE)
        or _has_from_comma_file_scan(body)
        or re.search(r"\b(?:SUMMARIZE|DESCRIBE|SHOW|EXPLAIN)\s+(?:\(\s*)*" + _FILE_PATH_IDENT_RE, body, re.IGNORECASE)
        or re.search(r"\bfile\s*\(", body_no_qident, re.IGNORECASE)
    ):
        raise ValueError("Direct file-path replacement scans in SQL queries are blocked.")
    if re.search(r"\b(?:range|generate_series|repeat|lpad|rpad|zeroblob|randomblob|printf|format)\s*\(", body_no_qident, re.IGNORECASE):
        raise ValueError("Potential resource-exhaustion generator function is blocked in read-only analysis mode.")
    replace_call_count = len(re.findall(r"\b(?:replace|regexp_replace)\s*\(", body_no_qident, re.IGNORECASE))
    if _max_nested_replace_depth(body) >= 2 or replace_call_count > 1:
        raise ValueError("Multiple or deeply nested replace() calls are blocked to prevent amplification DoS.")
    _check_like_glob_guards(sql)
    stripped = body.lstrip("(").strip()
    if not stripped:
        raise ValueError("SQL query is empty.")
    first_word = stripped.split(None, 1)[0].upper()
    if first_word not in {"SELECT", "WITH", "DESCRIBE", "SHOW", "SUMMARIZE"}:
        raise ValueError(
            f"Only read-only SQL queries (SELECT/WITH/DESCRIBE/SHOW/SUMMARIZE) "
            f"are allowed; got '{first_word}'."
        )
    if first_word == "WITH" and replace_call_count >= 1:
        raise ValueError("replace() inside WITH CTE queries is blocked to prevent amplification DoS.")
    match = _FORBIDDEN_SQL_TOKENS_RE.search(body_no_qident)
    if match:
        raise ValueError(
            f"Blocked SQL keyword/function '{match.group(1)}' in read-only analysis mode."
        )


class ExportOverInputError(ValueError):
    """The export destination refers to one of the source files."""


def compute_files_hash(files: list[str], all_varchar: bool = False) -> str:
    """Hash the ordered names and contents that determine the loaded table map."""
    # Older generations could silently omit a requested input.
    hasher = hashlib.sha256(b"data-analysis-inputs-v4-offline\0" + (b"all_varchar=1\0" if all_varchar else b"all_varchar=0\0"))
    for file_path in files:
        name = os.fsencode(os.path.basename(file_path))
        hasher.update(len(name).to_bytes(8, "big"))
        hasher.update(name)
        extension = os.path.splitext(file_path)[1].lower()
        if extension == ".csv":
            # Older generations may contain rows from a glob-matched neighbor.
            hasher.update(b"literal-csv-path\0")
        elif extension == ".xls":
            # Rebuild legacy caches that might have dropped a mixed-type sheet.
            hasher.update(b"legacy-xls-v2\0")
        file_hasher = hashlib.sha256()
        try:
            with open(file_path, "rb") as f:
                while chunk := f.read(8192):
                    file_hasher.update(chunk)
        except OSError:
            # Keep unreadable paths distinct, including POSIX surrogate escapes.
            hasher.update(b"missing\0")
            file_hasher = hashlib.sha256(os.fsencode(file_path))
        else:
            hasher.update(b"readable\0")
        # Fixed-width digests preserve file boundaries, even for empty files.
        hasher.update(file_hasher.digest())
    return hasher.hexdigest()


def _open_cached_generation(root: Path, files_hash: str):
    """Open one complete generation; invalid cache entries are ordinary misses."""
    con = None
    try:
        manifest = json.loads((root / f"{files_hash}.json").read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("format")) is not int
            or manifest["format"] != 1
        ):
            return None
        generation = manifest.get("generation")
        table_map = manifest.get("table_map")
        if not isinstance(generation, str) or not re.fullmatch(
            rf"{files_hash}\.[0-9a-f]{{32}}", generation
        ):
            return None
        if (
            not isinstance(table_map, dict)
            or not table_map
            or not all(
                isinstance(k, str) and isinstance(v, str) and k and v
                for k, v in table_map.items()
            )
        ):
            return None
        aliases = {name.casefold() for name in table_map}
        targets = {name.casefold() for name in table_map.values()}
        if len(aliases) != len(table_map) or len(targets) != len(table_map):
            return None
        if any(
            alias.casefold() in targets and alias.casefold() != target.casefold()
            for alias, target in table_map.items()
        ):
            return None
        directory = root / generation
        database = directory / "data.duckdb"
        if portable_guard.has_symlink_in_path(directory) or portable_guard.has_symlink_in_path(database):
            return None
        con = duckdb.connect(str(database), read_only=True)
        physical_tables = {
            row[0].casefold()
            for row in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main' AND table_type = 'BASE TABLE' "
                "AND table_catalog = current_database()"
            ).fetchall()
        }
        if targets != physical_tables:
            raise ValueError("Cached table map does not match its database")
        for table in table_map.values():
            quoted = '"' + table.replace('"', '""') + '"'
            con.execute(f"SELECT * FROM main.{quoted} LIMIT 0")
        return con, table_map
    except (OSError, ValueError, duckdb.Error):
        if con is not None:
            con.close()
        logger.debug("Ignoring unreadable analysis cache", exc_info=True)
        return None
    except BaseException:
        if con is not None:
            con.close()
        raise


@contextmanager
def _prepare_cache_manifest(
    root: Path, generation: str, table_map: dict[str, str]
) -> Iterator[str]:
    """Write and flush a private manifest before its atomic publication."""
    fd, temporary = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                {"format": 1, "generation": generation, "table_map": table_map},
                handle,
                ensure_ascii=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        yield temporary
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)



class _SqliteCompatCursor:
    """DuckDB-compatible cursor wrapper over sqlite3.Cursor."""
    def __init__(self, rows: list[tuple], description: list[tuple]):
        self._rows = rows
        self.description = description

    def fetchall(self) -> list[tuple]:
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchdf(self):
        import pandas as _pd
        cols = [d[0] for d in self.description] if self.description else []
        return _pd.DataFrame(self._rows, columns=cols)


class _SqliteCompatConn:
    """In-memory SQLite fallback connection mimicking the DuckDB interface used by analyze.py."""
    is_sqlite_fallback = True
    MAX_VM_STEPS = 200_000
    PROGRESS_INTERVAL = 1_000

    def __init__(self):
        self._conn = sqlite3.connect(":memory:")

    def execute(self, sql: str, params=None):
        s = sql.strip()
        m_desc = re.fullmatch(r'DESCRIBE\s+"((?:[^"]|"")+)"\s*;?', s, flags=re.IGNORECASE)
        if m_desc:
            tbl = m_desc.group(1).replace('""', '"')
            cur = self._conn.execute(f'PRAGMA table_info({_quote_identifier(tbl)})')
            info = cur.fetchall()
            if not info:
                raise RuntimeError(f"Table not found: {tbl}")
            rows = [(r[1], r[2] or "VARCHAR", "NO" if r[3] else "YES", None, r[4], None) for r in info]
            desc = [("column_name", "VARCHAR"), ("column_type", "VARCHAR"), ("null", "VARCHAR"), ("key", "VARCHAR"), ("default", "VARCHAR"), ("extra", "VARCHAR")]
            return _SqliteCompatCursor(rows, desc)
        m_view = re.match(r'^CREATE\s+OR\s+REPLACE\s+TEMP\s+VIEW\s+(".*?")\s+AS\s+SELECT\s+\*\s+FROM\s+main\.(".*?")$', s, flags=re.IGNORECASE)
        if m_view:
            vname, tname = m_view.group(1), m_view.group(2)
            self._conn.execute(f"DROP VIEW IF EXISTS temp.{vname}")
            self._conn.execute(f"CREATE TEMP VIEW {vname} AS SELECT * FROM main.{tname}")
            return _SqliteCompatCursor([], [])
        steps = [0]
        max_ticks = max(1, self.MAX_VM_STEPS // self.PROGRESS_INTERVAL)

        def _progress_guard() -> int:
            steps[0] += 1
            return 1 if steps[0] > max_ticks else 0

        self._conn.set_progress_handler(_progress_guard, self.PROGRESS_INTERVAL)
        try:
            cur = self._conn.execute(sql, params or ())
            rows = cur.fetchall() if cur.description else []
            desc = [(d[0], "VARCHAR") for d in (cur.description or [])]
            return _SqliteCompatCursor(rows, desc)
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise ValueError(
                    f"SQLite query exceeded maximum VM operation cap ({self.MAX_VM_STEPS} ops) "
                    "and was terminated to prevent DoS."
                ) from None
            raise
        finally:
            self._conn.set_progress_handler(None, 0)

    def close(self):
        self._conn.close()


def _infer_sqlite_col_type(values: list, all_varchar: bool) -> str:
    if all_varchar:
        return "VARCHAR"
    non_empty = [v for v in values if v is not None and str(v).strip() != ""]
    if not non_empty:
        return "VARCHAR"
    for v in non_empty:
        sv = str(v).strip()
        if len(sv) > 1 and sv[0] == "0" and sv[1].isdigit():
            return "VARCHAR"
    all_int = True
    all_float = True
    for v in non_empty:
        if isinstance(v, bool):
            all_int = all_float = False
            break
        sv = str(v).strip()
        try:
            int(sv)
        except ValueError:
            all_int = False
        try:
            fv = float(sv)
            if not math.isfinite(fv):
                all_float = False
        except ValueError:
            all_float = False
        if not all_float:
            break
    if all_int:
        return "BIGINT"
    if all_float:
        return "DOUBLE"
    return "VARCHAR"


def _insert_rows_sqlite(con: _SqliteCompatConn, table_name: str, headers: list[str], rows: list[list], all_varchar: bool) -> None:
    clean_headers = []
    seen: dict[str, int] = {}
    for idx, h in enumerate(headers):
        name = str(h).strip() if h is not None and str(h).strip() else f"column_{idx + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        clean_headers.append(name)
    col_types = []
    for ci in range(len(clean_headers)):
        col_vals = [r[ci] if ci < len(r) else None for r in rows]
        col_types.append(_infer_sqlite_col_type(col_vals, all_varchar))
    col_defs = ", ".join(f"{_quote_identifier(h)} {t}" for h, t in zip(clean_headers, col_types))
    con._conn.execute(f"CREATE TABLE {_quote_identifier(table_name)} ({col_defs})")
    if rows:
        placeholders = ", ".join("?" for _ in clean_headers)
        cast_rows = []
        for r in rows:
            padded = list(r) + [None] * max(0, len(clean_headers) - len(r))
            out_r = []
            for val, ctype in zip(padded[:len(clean_headers)], col_types):
                if val is None or (isinstance(val, str) and val.strip() == ""):
                    out_r.append(None)
                elif ctype == "BIGINT":
                    out_r.append(int(str(val).strip()))
                elif ctype == "DOUBLE":
                    out_r.append(float(str(val).strip()))
                else:
                    out_r.append(str(val))
            cast_rows.append(tuple(out_r))
        con._conn.executemany(
            f"INSERT INTO {_quote_identifier(table_name)} VALUES ({placeholders})",
            cast_rows,
        )


def _load_files_sqlite(con: _SqliteCompatConn, files: list[str], all_varchar: bool = False) -> dict[str, str]:
    table_map: dict[str, str] = {}
    for file_path in files:
        portable_guard.reject_symlink_path(file_path)
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        ext = os.path.splitext(file_path)[1].lower()
        base = os.path.splitext(os.path.basename(file_path))[0]
        if ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            with open(file_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = list(csv.reader(f, delimiter=delim))
            if not reader:
                continue
            headers, data_rows = reader[0], reader[1:]
            orig_name, tbl_name = _allocate_table_names(base, table_map)
            _insert_rows_sqlite(con, tbl_name, headers, data_rows, all_varchar)
            table_map[orig_name] = tbl_name
        elif ext == ".xlsx":
            openpyxl = _require_openpyxl()
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            try:
                for sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
                    if not all_rows:
                        continue
                    headers, data_rows = all_rows[0], all_rows[1:]
                    raw_name = sheet_name
                    orig_name, tbl_name = _allocate_table_names(raw_name, table_map)
                    _insert_rows_sqlite(con, tbl_name, headers, data_rows, all_varchar)
                    table_map[orig_name] = tbl_name
            finally:
                wb.close()
        elif ext == ".json":
            payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
            records = payload if isinstance(payload, list) else [payload]
            if not records:
                continue
            headers = list(dict.fromkeys(k for rec in records if isinstance(rec, dict) for k in rec.keys()))
            data_rows = [[rec.get(h) if isinstance(rec, dict) else None for h in headers] for rec in records]
            orig_name, tbl_name = _allocate_table_names(base, table_map)
            _insert_rows_sqlite(con, tbl_name, headers, data_rows, all_varchar)
            table_map[orig_name] = tbl_name
        else:
            raise ValueError(f"Unsupported file format in SQLite fallback: {ext}")
    return table_map


@contextmanager
def open_analysis_cache(files: list[str], all_varchar: bool = False):
    """Own a read-only analysis connection (DuckDB cache, or transparent in-memory SQLite fallback)."""
    for _fp in files:
        portable_guard.reject_symlink_path(_fp)
    if duckdb is None:
        con = _SqliteCompatConn()
        try:
            table_map = _load_files_sqlite(con, files, all_varchar=all_varchar)
            yield con, table_map
        finally:
            con.close()
        return
    _require_duckdb()
    files_hash = compute_files_hash(files, all_varchar=all_varchar)
    root = Path(CACHE_DIR) / "generations-v1"
    root.mkdir(parents=True, exist_ok=True)
    cached = _open_cached_generation(root, files_hash)
    if cached is not None:
        con, table_map = cached
        con.execute("SET enable_external_access = false;")
        logger.info("Cache hit! Using complete cached generation")
        try:
            yield con, table_map
        finally:
            con.close()
        return

    generation = f"{files_hash}.{uuid.uuid4().hex}"
    directory = root / generation
    directory.mkdir(mode=0o700)
    database = directory / "data.duckdb"
    con = None
    possibly_published = False
    try:
        logger.info("Loading files into a private cache generation...")
        con = duckdb.connect(str(database))
        table_map = load_files(con, files, all_varchar=all_varchar)
        if not table_map:
            logger.error("No tables were loaded. Check file paths and formats.")
            raise SystemExit(1)
        con.close()
        con = None
        # Never expose a database still owned by a writer, including the first
        # invocation's analysis action. Other processes may already be readers.
        con = duckdb.connect(str(database), read_only=True)
        con.execute("SET enable_external_access = false;")
        destination = root / f"{files_hash}.json"
        with _prepare_cache_manifest(root, generation, table_map) as temporary:
            # Replacement may succeed before an interruption reaches Python.
            possibly_published = True
            try:
                os.replace(temporary, destination)
            except BaseException:
                # A successful replacement consumes this unique source even
                # if a concurrent builder has since replaced the destination.
                if os.path.exists(temporary):
                    possibly_published = False
                raise
        logger.info("Loaded %s table(s): %s", len(table_map), ", ".join(table_map))
        yield con, table_map
    finally:
        if con is not None:
            con.close()
        if not possibly_published:
            shutil.rmtree(directory)


def sanitize_table_name(name: str) -> str:
    """Sanitize a sheet/file name into a valid SQL table name."""
    sanitized = re.sub(r"[^\w]", "_", name)
    if sanitized and sanitized[0].isdigit():
        sanitized = f"t_{sanitized}"
    return sanitized


def _quote_identifier(name: str) -> str:
    """Quote a SQL identifier, including embedded double quotes."""
    return '"' + name.replace('"', '""') + '"'


def _allocate_table_names(name: str, table_map: dict[str, str]) -> tuple[str, str]:
    """Keep lookup aliases and SQL names unique, including case-only collisions."""
    reserved = {n.casefold() for n in (*table_map.keys(), *table_map.values())}
    base = sanitize_table_name(name)
    table_name = base
    counter = 1
    while table_name.casefold() in reserved:
        table_name = f"{base}_{counter}"
        counter += 1
    # An original name must never redirect an earlier canonical SQL name.
    alias = table_name if name.casefold() in reserved else name
    return alias, table_name


def load_files(con: duckdb.DuckDBPyConnection, files: list[str], all_varchar: bool = False) -> dict[str, str]:
    """
    Load Excel/CSV files into DuckDB tables.

    Returns unique lookup aliases mapped to their canonical SQL table names.
    """
    table_map: dict[str, str] = {}

    for file_path in files:
        if not os.path.exists(file_path):
            raise ValueError(f"File not found: {file_path}")

        ext = os.path.splitext(file_path)[1].lower()

        if ext in (".xlsx", ".xls"):
            _load_excel(con, file_path, table_map, all_varchar=all_varchar)
        elif ext == ".csv":
            _load_csv(con, file_path, table_map, all_varchar=all_varchar)
        else:
            raise ValueError(f"Unsupported file format: {ext} ({file_path})")

    return table_map


def _load_excel(
    con: duckdb.DuckDBPyConnection,
    file_path: str,
    table_map: dict[str, str],
    all_varchar: bool = False,
) -> None:
    """Load all sheets from an Excel file offline via openpyxl (no external extension download)."""
    if os.path.splitext(file_path)[1].lower() == ".xls":
        _load_legacy_excel(con, file_path, table_map, all_varchar=all_varchar)
        return

    openpyxl = _require_openpyxl()
    import pandas

    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    try:
        for sheet_name in wb.sheetnames:
            alias, table_name = _allocate_table_names(sheet_name, table_map)
            try:
                ws = wb[sheet_name]
                rows_iter = ws.iter_rows(values_only=True)
                raw_header = next(rows_iter, None)
                if raw_header is None:
                    logger.warning(f"  Skipping empty sheet '{sheet_name}'")
                    continue
                seen_cols: dict[str, int] = {}
                headers: list[str] = []
                for idx, h in enumerate(raw_header):
                    base = str(h).strip() if h is not None and str(h).strip() else f"col_{idx + 1}"
                    if base in seen_cols:
                        seen_cols[base] += 1
                        headers.append(f"{base}_{seen_cols[base]}")
                    else:
                        seen_cols[base] = 0
                        headers.append(base)
                data_rows = []
                for r in rows_iter:
                    vals = list(r[: len(headers)])
                    if len(vals) < len(headers):
                        vals.extend([None] * (len(headers) - len(vals)))
                    if all_varchar:
                        vals = [None if v is None else str(v) for v in vals]
                    data_rows.append(vals)
                frame = pandas.DataFrame(data_rows, columns=headers)
                if not all_varchar:
                    for col_name, col in frame.items():
                        kind = pandas.api.types.infer_dtype(col, skipna=True)
                        if kind in ("mixed", "mixed-integer"):
                            frame[col_name] = col.map(str, na_action="ignore")
                con.from_df(frame).create(table_name)
                table_map[alias] = table_name
                logger.info(
                    f"  Loaded sheet '{sheet_name}' -> table '{table_name}' ({len(frame)} rows)"
                )
            except Exception as e:
                logger.warning(f"  Failed to load sheet '{sheet_name}': {e}")
    finally:
        wb.close()


def _load_legacy_excel(
    con: duckdb.DuckDBPyConnection,
    file_path: str,
    table_map: dict[str, str],
    all_varchar: bool = False,
) -> None:
    """Read BIFF workbooks with xlrd through pandas, preserving inferred types."""
    try:
        import pandas
        import xlrd  # noqa: F401 -- check the optional engine before opening a file
    except ImportError:
        raise SystemExit(
            "Legacy .xls analysis requires pandas and xlrd. Prepare this Python "
            "environment with: python -m pip install pandas xlrd"
        ) from None

    try:
        workbook = pandas.ExcelFile(file_path, engine="xlrd")
    except Exception as exc:
        logger.warning(f"  Failed to load workbook '{file_path}': {exc}")
        return

    with workbook:
        for sheet_name in workbook.sheet_names:
            alias, table_name = _allocate_table_names(sheet_name, table_map)
            try:
                # Preserve literal strings such as "NA" and "00123"; only
                # empty cells become nulls before DuckDB infers column types.
                frame = workbook.parse(
                    sheet_name,
                    dtype=str if all_varchar else object,
                    keep_default_na=False,
                    na_values=[""],
                )
                if frame.columns.empty:
                    logger.warning(f"  Skipping empty sheet '{sheet_name}'")
                    continue
                for column_name, column in frame.items():
                    # Excel permits unrelated cell types in the same column.
                    # Normalize those columns before DuckDB chooses a SQL type.
                    kind = pandas.api.types.infer_dtype(column, skipna=True)
                    if kind in ("mixed", "mixed-integer"):
                        frame[column_name] = column.map(str, na_action="ignore")
                original_sample = con.execute(
                    "SELECT current_setting('pandas_analyze_sample')"
                ).fetchone()[0]
                try:
                    # Infer compatible types from all rows, including rare values.
                    con.execute(
                        "SET pandas_analyze_sample = ?",
                        [max(original_sample, len(frame))],
                    )
                    con.from_df(frame).create(table_name)
                finally:
                    con.execute("SET pandas_analyze_sample = ?", [original_sample])
                table_map[alias] = table_name
                logger.info(
                    f"  Loaded sheet '{sheet_name}' -> table '{table_name}' ({len(frame)} rows)"
                )
            except Exception as e:
                logger.warning(f"  Failed to load sheet '{sheet_name}': {e}")


@contextmanager
def _csv_source(file_path: str):
    """Give DuckDB one local file, even when its name looks like a glob."""
    path = str(Path(file_path).absolute())
    pattern = glob.escape(path)
    if pattern == path:
        yield path
    elif int(duckdb.__version__.split(".")[0]) >= 2:
        # DuckDB accepts a list of explicit file entries without expanding globs.
        yield [{"filename": path}]
    elif os.name == "nt" or "\\" not in path:
        yield pattern
    else:
        # Older glob readers split even POSIX filenames on literal backslashes.
        with tempfile.TemporaryDirectory() as directory:
            alias = Path(directory) / "input.csv"
            try:
                alias.symlink_to(path)
            except OSError:
                shutil.copyfile(path, alias)
            yield glob.escape(str(alias))


def _load_csv(
    con: duckdb.DuckDBPyConnection,
    file_path: str,
    table_map: dict[str, str],
    all_varchar: bool = False,
) -> None:
    """Load a CSV file into a DuckDB table."""
    base_name = os.path.splitext(os.path.basename(file_path))[0]
    alias, table_name = _allocate_table_names(base_name, table_map)

    try:
        with _csv_source(file_path) as source:
            if all_varchar:
                con.execute(
                    f"CREATE TABLE {_quote_identifier(table_name)} AS SELECT * FROM read_csv_auto(?, all_varchar=true)",
                    [source],
                )
            else:
                con.execute(
                    f"CREATE TABLE {_quote_identifier(table_name)} AS SELECT * FROM read_csv_auto(?)",
                    [source],
                )
        table_map[alias] = table_name
        row_count = con.execute(
            f"SELECT COUNT(*) FROM {_quote_identifier(table_name)}"
        ).fetchone()[0]
        logger.info(
            f"  Loaded CSV '{base_name}' -> table '{table_name}' ({row_count} rows)"
        )
    except (duckdb.Error, OSError) as e:
        reason = str(e).strip().split("\n", 1)[0]
        # DuckDB's wording differs between versions, so decode the bytes instead.
        if isinstance(e, duckdb.Error) and _is_readable_non_utf8(file_path):
            reason = (
                "the file is not valid UTF-8. Convert it to UTF-8 (for example, "
                'save it as "CSV UTF-8" in Excel) and run the analysis again.'
            )
        raise ValueError(f"Failed to load CSV '{file_path}': {reason}") from e


def _is_readable_non_utf8(file_path: str) -> bool:
    """Stream the file through a UTF-8 decoder after DuckDB rejected it."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with open(file_path, "rb") as handle:
            while chunk := handle.read(1 << 16):
                decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return True
    except OSError:
        # Keep DuckDB's original diagnostic when the file cannot be reread.
        return False
    return False


def action_inspect(con: duckdb.DuckDBPyConnection, table_map: dict[str, str]) -> str:
    """Inspect the schema of all loaded tables."""
    output_parts = []

    for original_name, table_name in table_map.items():
        output_parts.append(f"\n{'=' * 60}")
        output_parts.append(f'Table: {original_name} (SQL name: "{table_name}")')
        output_parts.append(f"{'=' * 60}")

        # Get row count
        row_count = con.execute(
            f"SELECT COUNT(*) FROM {_quote_identifier(table_name)}"
        ).fetchone()[0]
        output_parts.append(f"Rows: {row_count}")

        # Get column info
        columns = con.execute(f"DESCRIBE {_quote_identifier(table_name)}").fetchall()
        output_parts.append(f"\nColumns ({len(columns)}):")
        output_parts.append(f"{'Name':<30} {'Type':<15} {'Nullable'}")
        output_parts.append(f"{'-' * 30} {'-' * 15} {'-' * 8}")
        for col in columns:
            col_name, col_type, nullable = col[0], col[1], col[2]
            output_parts.append(f"{col_name:<30} {col_type:<15} {nullable}")

        # Get non-null counts per column
        col_names = [col[0] for col in columns]
        non_null_parts = []
        for c in col_names:
            non_null_parts.append(f"COUNT({_quote_identifier(c)})")
        non_null_sql = (
            f"SELECT {', '.join(non_null_parts)} FROM {_quote_identifier(table_name)}"
        )
        try:
            non_null_counts = con.execute(non_null_sql).fetchone()
            output_parts.append("\nNon-null counts:")
            for i, c in enumerate(col_names):
                output_parts.append(f"  {c}: {non_null_counts[i]} / {row_count}")
        except Exception:
            pass

        # Sample data (first 5 rows)
        output_parts.append("\nSample data (first 5 rows):")
        try:
            sample = con.execute(
                f"SELECT * FROM {_quote_identifier(table_name)} LIMIT 5"
            ).fetchdf()
            output_parts.append(sample.to_string(index=False))
        except Exception:
            sample = con.execute(
                f"SELECT * FROM {_quote_identifier(table_name)} LIMIT 5"
            ).fetchall()
            header = [col[0] for col in columns]
            output_parts.append("  " + " | ".join(header))
            for row in sample:
                output_parts.append("  " + " | ".join(str(v) for v in row))

    result = "\n".join(output_parts)
    print(result)
    return result


def action_query(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    table_map: dict[str, str],
    output_file: str | None = None,
    *,
    input_files: Sequence[str] = (),
) -> str:
    """Execute a SQL query and return/export results."""
    _validate_readonly_sql(sql)
    try:
        # Let DuckDB resolve identifiers without rewriting SQL literals, column
        # names, comments, or CTEs. Temporary views also work on read-only caches.
        for original_name, table_name in table_map.items():
            if original_name != table_name:
                con.execute(
                    f"CREATE OR REPLACE TEMP VIEW {_quote_identifier(original_name)} "
                    f"AS SELECT * FROM main.{_quote_identifier(table_name)}"
                )
        result = con.execute(sql)
        columns = [desc[0] for desc in result.description]
        column_types = [desc[1] for desc in result.description]
        rows = result.fetchall()
    except Exception as e:
        error_msg = f"SQL Error: {e}\n\nAvailable tables:\n"
        for orig, tbl in table_map.items():
            cols = con.execute(f"DESCRIBE {_quote_identifier(tbl)}").fetchall()
            col_names = [c[0] for c in cols]
            error_msg += f'  "{tbl}" ({orig}): {", ".join(col_names)}\n'
        print(error_msg)
        return error_msg

    # Format output
    if output_file:
        return _export_results(
            columns,
            rows,
            output_file,
            input_files=input_files,
            column_types=column_types,
        )

    # Print as table
    return _format_table(columns, rows)


def _format_table(columns: list[str], rows: list[tuple]) -> str:
    """Format query results as a readable table."""
    if not rows:
        msg = "Query returned 0 rows."
        print(msg)
        return msg

    rows = [["NULL" if v is None else _text_cell(v) for v in row] for row in rows]

    # Calculate column widths
    col_widths = [len(str(c)) for c in columns]
    for row in rows:
        for i, val in enumerate(row):
            col_widths[i] = max(col_widths[i], len(val))

    # Cap column width
    max_width = 40
    col_widths = [min(w, max_width) for w in col_widths]

    # Build table
    parts = []
    header = " | ".join(str(c).ljust(col_widths[i]) for i, c in enumerate(columns))
    separator = "-+-".join("-" * col_widths[i] for i in range(len(columns)))
    parts.append(header)
    parts.append(separator)
    for row in rows:
        row_str = " | ".join(
            v[:max_width].ljust(col_widths[i]) for i, v in enumerate(row)
        )
        parts.append(row_str)

    parts.append(f"\n({len(rows)} rows)")
    result = "\n".join(parts)
    print(result)
    return result


# Nested text cells (CSV, Markdown, console) share _json_default for DECIMAL but
# not _json_value: that one is the lossless JSON export and raises on non-finite
# floats and colliding MAP keys, while a display cell must always render. It
# also uses isoformat() where a text cell shows the same str() as a top-level one.
def _text_value(value: object) -> object:
    """Convert a nested DuckDB value to JSON-ready data, with text for MAP keys."""
    if isinstance(value, dict):
        # Keys that print the same, possible only with UNION keys, keep the
        # last entry. This is display text; use the JSON export for exact keys.
        return {
            key
            if key is None or isinstance(key, (str, int, float, bool))
            else str(_text_value(key)): _text_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_text_value(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, Decimal):
        try:
            return _json_default(value)
        except ValueError:
            return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        # Bare NaN/Infinity are not valid JSON, so nested cells carry them as strings.
        return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # DATE, TIME, TIMESTAMP, INTERVAL, UUID: the text a top-level cell gets.
    return str(value)


def _text_cell(value: object) -> str:
    """Render one result value for CSV, Markdown or the console without Python reprs."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(_text_value(value), ensure_ascii=False)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return str(value)


# Keep table escapes and encode inline markup as text. Character references
# avoid producing backslash-bracket pairs that the preview treats as LaTeX.
_MARKDOWN_CELL_ESCAPES = str.maketrans(
    {
        **{char: f"&#{ord(char)};" for char in "*_[]`~$@"},
        "\\": r"\\",
        "|": r"\|",
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
    }
)
_MARKDOWN_AUTOLINK_PREFIX = re.compile(r"https?:(?=//)|www\.", re.IGNORECASE)


def _markdown_cell(value: object) -> str:
    """Preserve cell text and render only source line breaks as ``<br>``."""
    escaped = _text_cell(value).translate(_MARKDOWN_CELL_ESCAPES)
    # GFM can consume entities verbatim inside a bare autolink. Defer link
    # detection until after entity decoding by escaping the prefix punctuation.
    escaped = _MARKDOWN_AUTOLINK_PREFIX.sub(
        lambda match: f"{match[0][:-1]}&#{ord(match[0][-1])};", escaped
    )
    return escaped.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _json_default(value: object) -> object:
    """Write DECIMAL results as JSON numbers only when no digits are lost."""
    if isinstance(value, Decimal):
        number = float(value)
        # The shortest float text must still compare equal to the original.
        if Decimal(repr(number)) == value:
            return number
        # Large integers such as -2**63 are exact doubles whose repr is shortened.
        if value == value.to_integral_value() and Decimal(number) == value:
            return int(value)
        raise ValueError(
            f"DECIMAL value {value} cannot be exported as an exact JSON number. "
            "CAST it to DOUBLE to accept rounding, or to VARCHAR to keep every digit."
        )
    return str(value)


def _lossy_map_key_type(column_type: object) -> str | None:
    """Return a MAP key type, at any depth, whose entries fetchall() can merge."""
    type_id = getattr(column_type, "id", None)
    if type_id not in ("map", "list", "array", "struct", "union"):
        return None
    children = list(column_type.children)
    # UNION keys that DuckDB keeps apart (1.50 and 1.5) become one equal Python
    # key, and so do TIMESTAMP_NS keys within a microsecond.
    if type_id == "map" and children[0][1].id in ("union", "timestamp_ns"):
        return str(children[0][1])
    for _, child in children:
        found = _lossy_map_key_type(child)
        if found:
            return found
    return None


def _json_key(key: object, column: str) -> str:
    """Return the text a JSON object key is written as."""
    if isinstance(key, str):
        return key
    if key is None or isinstance(key, (bool, int, float)):
        # NaN and Infinity raise ValueError here, as they do for values.
        return json.dumps(key, allow_nan=False)
    return str(_json_value(key, column))


def _json_value(value: object, column: str) -> object:
    """Convert a DuckDB value to JSON form at any depth, including MAP keys."""
    if isinstance(value, dict):
        converted: dict[str, object] = {}
        for key, item in value.items():
            name = _json_key(key, column)
            if name in converted:
                raise ValueError(
                    "JSON export requires MAP keys that stay distinct as JSON text; "
                    f"column {column!r} has duplicate key {name!r}. "
                    "CAST the MAP keys to one type, such as VARCHAR, in SQL."
                )
            converted[name] = _json_value(item, column)
        return converted
    if isinstance(value, (list, tuple)):
        return [_json_value(item, column) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


def _validate_export_target(output_file: str, input_files: Sequence[str]) -> None:
    target_path = Path(output_file)
    if os.path.islink(output_file) or portable_guard.has_symlink_in_path(target_path):
        raise ValueError(f"Refusing to write to symlink or symlinked parent directory: {output_file}")
    if not input_files or not os.path.exists(output_file):
        return
    for file_path in input_files:
        if os.path.exists(file_path) and os.path.samefile(output_file, file_path):
            raise ExportOverInputError(
                f"--output-file {output_file} refers to input file {file_path}"
            )


def _export_results(
    columns: list[str],
    rows: list[tuple],
    output_file: str,
    *,
    input_files: Sequence[str] = (),
    column_types: Sequence[object] = (),
) -> str:
    """Export query results to a file (CSV, JSON, or Markdown)."""
    _validate_export_target(output_file, input_files)
    os.makedirs(os.path.dirname(output_file) or ".", exist_ok=True)
    # Preparing the parent can make a previously unresolved target reachable.
    _validate_export_target(output_file, input_files)
    ext = os.path.splitext(output_file)[1].lower()

    if ext == ".csv":
        import csv

        def _safe_csv_cell(raw_val: str) -> str:
            if not raw_val:
                return raw_val
            _danger = ("=", "+", "-", "\u2212", "@", "|", "\t", "\r", "\n", "\u2028", "\u2029", "\x85")
            def _line_danger(line: str) -> bool:
                if not line:
                    return False
                if line[0] in _danger or unicodedata.normalize("NFKC", line[0]) in ("=", "+", "-", "\u2212", "@", "|"):
                    return True
                i, n = 0, len(line)
                while i < n and (line[i].isspace() or unicodedata.category(line[i]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs")):
                    i += 1
                if i < n:
                    if line[i] in _danger or unicodedata.normalize("NFKC", line[i]) in ("=", "+", "-", "\u2212", "@", "|"):
                        return True
                return False
            if any(ch in raw_val for ch in ("\n", "\r", "\u2028", "\u2029", "\x85")):
                parts = re.split(r"(\r\n|\r|\n|\u2028|\u2029|\x85)", raw_val)
                out_parts = [p if k % 2 == 1 else ("'" + p if _line_danger(p) else p) for k, p in enumerate(parts)]
                res = "".join(out_parts)
                return ("'" + res) if _line_danger(res) else res
            return ("'" + raw_val) if _line_danger(raw_val) else raw_val

        with open(output_file, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([_safe_csv_cell(str(c)) for c in columns])
            writer.writerows([_safe_csv_cell(_text_cell(v)) for v in row] for row in rows)

    elif ext == ".json":
        duplicates = [name for name, count in Counter(columns).items() if count > 1]
        if duplicates:
            raise ValueError(
                "JSON export requires unique column names; duplicates: "
                + ", ".join(repr(name) for name in duplicates)
                + ". Use SQL aliases (AS) to give each result column a distinct name."
            )
        for col, column_type in zip(columns, column_types):
            key_type = _lossy_map_key_type(column_type)
            if key_type:
                hint = f"map_entries({_quote_identifier(col)})"
                raise ValueError(
                    "JSON export requires MAP keys that Python keeps apart; "
                    f"column {col!r} has keys of type {key_type}, where keys such "
                    "as 1.50 and 1.5 in a UNION, or timestamps a nanosecond apart, "
                    f"merge and lose entries. Use {hint} in SQL to export "
                    "key-value pairs as a list, or CAST the keys to one plain "
                    "type, such as VARCHAR."
                )
        records = [
            {col: _json_value(val, col) for col, val in zip(columns, row)}
            for row in rows
        ]
        # Reject non-JSON numbers, including nested values, before touching the
        # destination so a failed export cannot overwrite an existing result.
        serialized = json.dumps(
            records,
            indent=2,
            ensure_ascii=False,
            default=_json_default,
            allow_nan=False,
        )
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(serialized)

    elif ext == ".md":
        with open(output_file, "w", encoding="utf-8") as f:
            # Header
            f.write("| " + " | ".join(_markdown_cell(c) for c in columns) + " |\n")
            f.write("| " + " | ".join("---" for _ in columns) + " |\n")
            # Rows
            for row in rows:
                f.write("| " + " | ".join(_markdown_cell(v) for v in row) + " |\n")
    else:
        msg = f"Unsupported output format: {ext}. Use .csv, .json, or .md"
        print(msg)
        return msg

    msg = f"Results exported to {output_file} ({len(rows)} rows)"
    print(msg)
    return msg


def action_summary(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    table_map: dict[str, str],
) -> str:
    """Generate statistical summary for a table."""
    # Resolve table name
    resolved = _quote_identifier(table_map.get(table_name, table_name))

    try:
        columns = con.execute(f"DESCRIBE {resolved}").fetchall()
    except Exception:
        available = ", ".join(f'"{t}" ({o})' for o, t in table_map.items())
        msg = f"Table '{table_name}' not found. Available tables: {available}"
        print(msg)
        return msg

    row_count = con.execute(f"SELECT COUNT(*) FROM {resolved}").fetchone()[0]

    output_parts = []
    output_parts.append(f"\nStatistical Summary: {table_name}")
    output_parts.append(f"Total rows: {row_count}")
    output_parts.append(f"{'=' * 70}")

    numeric_types = {
        "BIGINT",
        "INTEGER",
        "SMALLINT",
        "TINYINT",
        "DOUBLE",
        "FLOAT",
        "DECIMAL",
        "HUGEINT",
        "REAL",
        "NUMERIC",
    }

    for col in columns:
        col_name, col_type = col[0], col[1].upper()
        quoted_col = _quote_identifier(col_name)
        output_parts.append(f"\n--- {col_name} ({col[1]}) ---")

        # Check base type (strip parameterized parts)
        base_type = re.sub(r"\(.*\)", "", col_type).strip()

        if base_type in numeric_types:
            try:
                if getattr(con, "is_sqlite_fallback", False):
                    vals = sorted(
                        float(r[0])
                        for r in con.execute(f"SELECT {quoted_col} FROM {resolved} WHERE {quoted_col} IS NOT NULL").fetchall()
                    )
                    cnt = len(vals)
                    nulls = row_count - cnt
                    if cnt:
                        stats = (
                            cnt,
                            statistics.mean(vals),
                            statistics.stdev(vals) if cnt > 1 else 0.0,
                            vals[0],
                            vals[int(0.25 * (cnt - 1))],
                            statistics.median(vals),
                            vals[int(0.75 * (cnt - 1))],
                            vals[-1],
                            nulls,
                        )
                    else:
                        stats = (0, None, None, None, None, None, None, None, nulls)
                else:
                    stats = con.execute(f"""
                        SELECT
                            COUNT({quoted_col}) as count,
                            AVG({quoted_col})::DOUBLE as mean,
                            STDDEV({quoted_col})::DOUBLE as std,
                            MIN({quoted_col}) as min,
                            QUANTILE_CONT({quoted_col}, 0.25) as q25,
                            MEDIAN({quoted_col}) as median,
                            QUANTILE_CONT({quoted_col}, 0.75) as q75,
                            MAX({quoted_col}) as max,
                            COUNT(*) - COUNT({quoted_col}) as null_count
                        FROM {resolved}
                    """).fetchone()
                labels = [
                    "count",
                    "mean",
                    "std",
                    "min",
                    "25%",
                    "50%",
                    "75%",
                    "max",
                    "nulls",
                ]
                for label, val in zip(labels, stats):
                    if isinstance(val, float):
                        output_parts.append(f"  {label:<8}: {val:,.4f}")
                    else:
                        output_parts.append(f"  {label:<8}: {val}")
            except Exception as e:
                output_parts.append(f"  Error computing stats: {e}")
        else:
            try:
                if getattr(con, "is_sqlite_fallback", False):
                    cnt_row = con.execute(
                        f"SELECT COUNT({quoted_col}), COUNT(DISTINCT {quoted_col}), COUNT(*) - COUNT({quoted_col}) FROM {resolved}"
                    ).fetchone()
                    top_one = con.execute(
                        f"SELECT {quoted_col} FROM {resolved} WHERE {quoted_col} IS NOT NULL GROUP BY {quoted_col} ORDER BY COUNT(*) DESC LIMIT 1"
                    ).fetchone()
                    stats = (cnt_row[0], cnt_row[1], top_one[0] if top_one else None, cnt_row[2])
                else:
                    stats = con.execute(f"""
                        SELECT
                            COUNT({quoted_col}) as count,
                            COUNT(DISTINCT {quoted_col}) as unique_count,
                            MODE({quoted_col}) as mode_val,
                            COUNT(*) - COUNT({quoted_col}) as null_count
                        FROM {resolved}
                    """).fetchone()
                output_parts.append(f"  count   : {stats[0]}")
                output_parts.append(f"  unique  : {stats[1]}")
                output_parts.append(f"  top     : {stats[2]}")
                output_parts.append(f"  nulls   : {stats[3]}")

                # Show top 5 values
                top_vals = con.execute(f"""
                    SELECT {quoted_col}, COUNT(*) as freq
                    FROM {resolved}
                    WHERE {quoted_col} IS NOT NULL
                    GROUP BY {quoted_col}
                    ORDER BY freq DESC
                    LIMIT 5
                """).fetchall()
                if top_vals:
                    output_parts.append("  top values:")
                    for val, freq in top_vals:
                        pct = (freq / row_count * 100) if row_count > 0 else 0
                        output_parts.append(f"    {val}: {freq} ({pct:.1f}%)")
            except Exception as e:
                output_parts.append(f"  Error computing stats: {e}")

    result = "\n".join(output_parts)
    print(result)
    return result


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Analyze Excel/CSV files using DuckDB")
    parser.add_argument(
        "--files",
        nargs="+",
        required=True,
        help="Paths to Excel (.xlsx/.xls) or CSV files",
    )
    parser.add_argument(
        "--action",
        required=True,
        choices=["inspect", "query", "summary"],
        help="Action to perform: inspect, query, or summary",
    )
    parser.add_argument(
        "--sql",
        type=str,
        default=None,
        help="SQL query to execute (required for 'query' action)",
    )
    parser.add_argument(
        "--table",
        type=str,
        default=None,
        help="Table name for summary (required for 'summary' action)",
    )
    parser.add_argument(
        "--output-file",
        type=str,
        default=None,
        help="Path to export results (CSV/JSON/MD)",
    )
    parser.add_argument(
        "--all-varchar",
        action="store_true",
        help="Load all columns as VARCHAR to preserve leading zeros (Civil IDs, codes)",
    )
    args = parser.parse_args()

    # Validate arguments
    if args.action == "query" and not args.sql:
        parser.error("--sql is required for 'query' action")
    if args.action == "summary" and not args.table:
        parser.error("--table is required for 'summary' action")

    try:
        if args.action == "query" and args.output_file:
            _validate_export_target(args.output_file, args.files)

        with open_analysis_cache(args.files, all_varchar=args.all_varchar) as (con, table_map):
            if args.action == "inspect":
                action_inspect(con, table_map)
            elif args.action == "query":
                action_query(
                    con, args.sql, table_map, args.output_file, input_files=args.files
                )
            elif args.action == "summary":
                action_summary(con, args.table, table_map)
    except ExportOverInputError as exc:
        parser.error(str(exc))
    except (ValueError, RuntimeError) as exc:
        logger.error("Error: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
