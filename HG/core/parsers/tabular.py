"""CSV / TSV 与 SQLite 解析。"""
from __future__ import annotations

import csv
import io
import os
import sqlite3

from .base import detect_encoding, make_field, read_text
from ..models import FieldKind, ParsedFile, kind_of

MAX_ROWS = 4000
MAX_FIELDS = 6000


def _cell_kind(raw: str):
    t = raw.strip()
    if not t:
        return "", FieldKind.STR
    if t.lower() in ("true", "false"):
        return t.lower() == "true", FieldKind.BOOL
    try:
        if any(c in t for c in ".eE"):
            return float(t), FieldKind.FLOAT
        return int(t), FieldKind.INT
    except ValueError:
        pass
    return t, FieldKind.STR


def parse_csv(path: str) -> ParsedFile:
    text, enc, nl = read_text(path)
    ext = os.path.splitext(path)[1].lower()
    delim = "\t" if ext in (".tsv", ".tab") else ","
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except csv.Error:
        if ";" in sample and "," not in sample:
            delim = ";"
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    except Exception as e:
        return ParsedFile(path, "csv", raw_text=text, encoding=enc, newline=nl,
                          error=f"CSV 解析失败：{e}")
    rows = rows[:MAX_ROWS]
    has_header = len(rows) > 1 and all(len(c) < 80 for c in rows[0]) and \
        any(any(ch.isalpha() for ch in c) for c in rows[0])
    fields = []
    for i, row in enumerate(rows):
        if has_header and i == 0:
            continue
        for j, cell in enumerate(row[:200]):
            v, k = _cell_kind(cell)
            if k == FieldKind.STR and len(cell) > 64:
                continue
            col = rows[0][j] if has_header and j < len(rows[0]) else f"列{j + 1}"
            logical = f"行{i + 1}.{col}"
            f = make_field(path, "csv", logical, v, None)
            f.kind = k
            f.edit_kind = "csv"
            f.group = os.path.basename(path)
            f.locator = {"row": i, "col": j, "delimiter": delim,
                         "newline": nl, "encoding": enc}
            fields.append(f)
            if len(fields) >= MAX_FIELDS:
                break
        if len(fields) >= MAX_FIELDS:
            break
    meta = {"delimiter": delim, "rows": len(rows), "has_header": has_header,
            "quotechar": '"', "lineterminator": nl}
    return ParsedFile(path, "csv", fields, enc, text, nl, meta=meta,
                      error="" if fields else "表格中没有可编辑的数据")


def parse_sqlite(path: str) -> ParsedFile:
    try:
        uri = f"file:{path.replace('?', '%3f').replace('#', '%23')}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    except Exception as e:
        return ParsedFile(path, "sqlite", error=f"无法以只读方式打开数据库：{e}")

    fields = []
    meta: dict = {"tables": {}}
    try:
        for table in tables:
            q = '"' + table.replace('"', '""') + '"'
            try:
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({q})")]
                pk = [r[1] for r in con.execute(f"PRAGMA table_info({q})") if r[5]]
                has_rowid = True
                try:
                    con.execute(f"SELECT rowid FROM {q} LIMIT 1").fetchone()
                except sqlite3.Error:
                    has_rowid = False
                meta["tables"][table] = {"columns": cols, "pk": pk, "has_rowid": has_rowid}
                rows = con.execute(f"SELECT rowid AS __hg_rowid, * FROM {q} LIMIT {MAX_ROWS}").fetchall() \
                    if has_rowid else con.execute(f"SELECT * FROM {q} LIMIT {MAX_ROWS}").fetchall()
            except sqlite3.Error as e:
                meta["tables"][table] = {"error": str(e)}
                continue
            for ri, row in enumerate(rows):
                keys = row.keys()
                for col in cols:
                    if col not in keys:
                        continue
                    v = row[col]
                    if isinstance(v, (bytes, memoryview)) or v is None:
                        continue
                    if isinstance(v, str) and len(v) > 120:
                        continue
                    k = kind_of(v)
                    if k not in (FieldKind.INT, FieldKind.FLOAT, FieldKind.BOOL, FieldKind.STR):
                        continue
                    logical = f"{table}[{ri}].{col}"
                    f = make_field(path, "sqlite", logical, v, None)
                    f.kind = k
                    f.edit_kind = "sqlite"
                    f.group = f"{os.path.basename(path)} · {table}"
                    where = {"rowid": row["__hg_rowid"]} if has_rowid else \
                        {c: row[c] for c in pk}
                    f.locator = {"table": table, "where": where, "column": col}
                    fields.append(f)
                    if len(fields) >= MAX_FIELDS:
                        break
                if len(fields) >= MAX_FIELDS:
                    break
            if len(fields) >= MAX_FIELDS:
                break
    finally:
        con.close()
    return ParsedFile(path, "sqlite", fields, meta=meta,
                      error="" if fields else "数据库中没有可编辑的标量列")
