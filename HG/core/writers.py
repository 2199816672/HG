"""安全回写：保格式写入 + 写前备份 + 写后校验 + 失败自动回滚。"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field

from .backup import create_backup, restore
from .models import BackupEntry, Edit, FieldKind, ParsedFile, serialise
from .parsers.base import write_text


@dataclass
class ApplyResult:
    ok: bool = False
    written: int = 0
    verified: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    backup: BackupEntry | None = None
    rolled_back: bool = False


def _token_text(edit: Edit, ascii_escape: bool = False) -> str:
    f = edit.field
    v = edit.new_value
    if f.kind == FieldKind.STR:
        quote = f.locator.get("quote", "\"")
        if quote == "":
            return str(v)
        if quote == "'":
            return "'" + str(v).replace("'", "\\'") + "'"
        return json.dumps(str(v), ensure_ascii=ascii_escape)
    if f.kind == FieldKind.BOOL:
        return "true" if v else "false"
    return serialise(v, f.kind)


def _xml_token(edit: Edit, encoding: str) -> bytes:
    f = edit.field
    v = edit.new_value
    if f.kind == FieldKind.BOOL:
        s = "true" if v else "false"
    elif f.kind == FieldKind.STR:
        s = str(v)
    else:
        s = serialise(v, f.kind)
    if f.locator.get("xml") == "attr":
        s = html.escape(s, quote=True)
    else:
        s = html.escape(s, quote=False)
    return s.encode(encoding, errors="replace")


def _write_text(pf: ParsedFile, edits: list[Edit]) -> None:
    text = pf.raw_text or ""
    # 原文件用 \uXXXX 转义（常见于 Python / Unity 写的 JSON）时，新值也保持转义，
    # 避免写入明文中文后游戏按原编码读取失败
    ascii_escape = bool(pf.parser == "json" and
                        re.search(r"\\u[0-9a-fA-F]{4}", text[:20000]))
    for e in sorted(edits, key=lambda x: -(x.field.span[0] if x.field.span else 0)):
        a, b = e.field.span
        text = text[:a] + _token_text(e, ascii_escape) + text[b:]
    write_text(pf.path, text, pf.encoding)


def _write_xmlbytes(pf: ParsedFile, edits: list[Edit]) -> None:
    with open(pf.path, "rb") as f:
        raw = f.read()
    for e in sorted(edits, key=lambda x: -x.field.span[0]):
        a, b = e.field.span
        raw = raw[:a] + _xml_token(e, pf.encoding) + raw[b:]
    with open(pf.path, "wb") as f:
        f.write(raw)


def _write_csv(pf: ParsedFile, edits: list[Edit]) -> None:
    delim = pf.meta.get("delimiter", ",")
    src = (pf.raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    rows = list(csv.reader(io.StringIO(src, newline=""), delimiter=delim))
    for e in edits:
        r, c = e.field.locator.get("row"), e.field.locator.get("col")
        if r is None or c is None or r >= len(rows):
            raise ValueError(f"单元格定位失效：{e.field.path}")
        while len(rows[r]) <= c:
            rows[r].append("")
        v = e.new_value
        rows[r][c] = ("true" if v else "false") if e.field.kind == FieldKind.BOOL else str(v)
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=delim, lineterminator=pf.newline or "\n")
    w.writerows(rows)
    write_text(pf.path, buf.getvalue(), pf.encoding)


def _write_sqlite(pf: ParsedFile, edits: list[Edit]) -> None:
    con = sqlite3.connect(pf.path, timeout=8)
    try:
        con.execute("BEGIN")
        for e in edits:
            loc = e.field.locator
            where = loc.get("where") or {}
            if not where:
                raise ValueError(f"表 {loc.get('table')} 缺少可定位的主键/rowid，拒绝整表更新")
            table = '"' + str(loc["table"]).replace('"', '""') + '"'
            col = '"' + str(loc["column"]).replace('"', '""') + '"'
            cond = " AND ".join('"' + str(k).replace('"', '""') + '" = ?' for k in where)
            con.execute(f"UPDATE {table} SET {col} = ? WHERE {cond}",
                        [e.new_value] + list(where.values()))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _verify(pf: ParsedFile, edits: list[Edit]) -> tuple[int, list[str]]:
    """重新解析并比对逻辑路径上的值。"""
    from .parsers import parse_file
    try:
        fresh = parse_file(pf.path)
    except Exception as e:
        return 0, [f"{os.path.basename(pf.path)} 回读失败：{e}"]
    if fresh.error and not fresh.fields:
        return 0, [f"{os.path.basename(pf.path)} 回读失败：{fresh.error}"]
    lookup = {f.path: f.value for f in fresh.fields}
    ok, warns = 0, []
    for e in edits:
        if e.field.path not in lookup:
            warns.append(f"{e.field.path} 回读后未能定位（结构可能变化）")
            continue
        got = lookup[e.field.path]
        want = e.new_value
        same = (got == want) or (str(got) == str(want))
        if same:
            ok += 1
        else:
            warns.append(f"{e.field.path} 回读到 {got!r}，期望 {want!r}")
    return ok, warns


def apply_edits(parsed: list[ParsedFile], edits: list[Edit],
                root: str = "", backup_dir: str = "", dry_run: bool = False) -> ApplyResult:
    result = ApplyResult()
    by_path: dict[str, list[Edit]] = {}
    lookup = {p.path: p for p in parsed}
    for e in edits:
        f = e.field
        if not f:
            continue
        if not f.writable:
            result.errors.append(f"{f.path} 为只读字段，已跳过")
            continue
        if f.edit_kind in ("binary", "registry"):
            result.errors.append(f"{f.path} 的容器不支持自动回写")
            continue
        if f.edit_kind in ("text", "xmlbytes") and f.span is None:
            result.errors.append(f"{f.path} 缺少文本定位信息，已跳过")
            continue
        by_path.setdefault(f.source, []).append(e)
    if not by_path:
        result.errors.append("没有可应用的修改")
        return result
    if dry_run:
        result.ok = True
        result.written = len(by_path)
        result.warnings.append("预检通过，未实际写入")
        return result

    stale = [p for p in by_path if lookup.get(p) and lookup[p].is_stale()]
    if stale:
        result.errors.append(
            "文件在解析之后被改动过（可能是上次写入或外部程序），为避免覆盖，请先重新扫描：" +
            "、".join(os.path.basename(p) for p in stale[:3]))
        return result

    files = list(by_path)
    entry = create_backup(files, root or os.path.dirname(files[0]),
                          reason=f"修改 {sum(len(v) for v in by_path.values())} 个字段",
                          d=backup_dir)
    if not entry:
        result.errors.append("创建备份失败，为安全起见已中止全部写入")
        return result
    result.backup = entry

    writers = {
        "text": _write_text, "xmlbytes": _write_xmlbytes,
        "csv": _write_csv, "sqlite": _write_sqlite,
    }
    touched: list[str] = []
    for path, group in by_path.items():
        pf = lookup.get(path)
        if not pf:
            result.errors.append(f"缺少 {path} 的解析缓存")
            continue
        kinds = {e.field.edit_kind for e in group}
        if len(kinds) != 1:
            result.errors.append(f"{os.path.basename(path)} 存在混合写入类型，已跳过")
            continue
        try:
            writers[kinds.pop()](pf, group)
            touched.append(path)
            result.written += 1
        except Exception as ex:
            result.errors.append(f"{os.path.basename(path)} 写入失败：{ex}")

    for path in touched:
        group = by_path[path]
        pf = lookup[path]
        if any(e.field.edit_kind in ("text", "xmlbytes", "csv", "sqlite") for e in group):
            ok, warns = _verify(pf, group)
            result.verified += ok
            result.warnings.extend(warns)

    if result.errors:
        restored, errs = restore(entry)
        result.rolled_back = restored > 0
        result.warnings.append(f"存在失败项，已自动还原 {restored} 个文件")
        result.warnings.extend(errs)
    result.ok = result.written > 0 and not result.errors
    return result


@dataclass
class AddResult:
    ok: bool = False
    message: str = ""
    backup: BackupEntry | None = None


def add_entry(pf: ParsedFile | None, key: str, value, kind: FieldKind,
              backup_dir: str = "") -> AddResult:
    """向文本型配置追加一个条目。不支持的容器明确拒绝，不做猜测性改写。"""
    if not pf or not pf.path:
        return AddResult(False, "找不到目标文件的解析缓存")
    if pf.parser == "sqlite":
        return AddResult(False, "SQLite 新增行需要指定表与各列值，请用数据库工具或先编辑现有字段")
    if pf.parser == "xml":
        return AddResult(False, "XML 追加节点需要指定父节点与结构，HG 不自动插入")
    if pf.parser in ("unity", "unreal", "binary") or not pf.raw_text:
        return AddResult(False, "该类型不支持自动追加条目")
    if pf.parser not in ("json", "yaml", "ini", "toml", "kv", "csv"):
        return AddResult(False, f"{pf.parser} 暂不支持追加")

    # 关键：始终基于磁盘上的最新内容追加，绝不使用可能过期的解析缓存
    from .parsers.base import read_text
    text, enc, nl = read_text(pf.path)
    pf = ParsedFile(path=pf.path, parser=pf.parser, raw_text=text,
                    encoding=enc, newline=nl, meta=dict(pf.meta))

    entry = create_backup([pf.path], os.path.dirname(pf.path),
                          reason=f"新增条目 {key}", d=backup_dir)
    if not entry:
        return AddResult(False, "创建备份失败，已中止")
    # 直接构造一个临时 Field 以便复用序列化逻辑
    from .models import Field as F
    tmp = F(id="", source=pf.path, parser=pf.parser, path=key, label=key,
            value=value, kind=kind, locator={"quote": '"' if pf.parser == "json" else ""})
    tok = _token_text(Edit("", None, value, tmp))
    try:
        if pf.parser == "json":
            text = pf.raw_text.rstrip()
            close = text[-1]
            if close not in "}]":
                raise ValueError("JSON 顶层结构异常，无法安全追加")
            indent = "\n" + ("  " if "\n" in text else " ")
            body = text[:-1].rstrip()
            sep = "" if body.endswith("{") or body.endswith("[") else ","
            line = f"{sep}{indent}\"{key}\": {tok}"
            # 保持结尾换行风格
            tail = pf.newline if pf.raw_text.endswith(("\n", "\r")) else ""
            new_text = body + line + indent[:-2] + close + tail
            write_text(pf.path, new_text, pf.encoding)
        elif pf.parser == "csv":
            delim = pf.meta.get("delimiter", ",")
            src = pf.raw_text.replace("\r\n", "\n").replace("\r", "\n")
            rows = list(csv.reader(io.StringIO(src, newline=""), delimiter=delim))
            width = max(1, max((len(r) for r in rows), default=2))
            newrow = [""] * width
            newrow[0] = key
            newrow[min(1, width - 1)] = str(value)
            buf = io.StringIO(newline="")
            w = csv.writer(buf, delimiter=delim, lineterminator=pf.newline or "\n")
            w.writerows(rows + [newrow])
            write_text(pf.path, buf.getvalue(), pf.encoding)
        else:
            sep = ": " if pf.parser == "yaml" else " = "
            raw_tok = tok if kind != FieldKind.STR else str(value)
            prefix = "" if pf.raw_text.endswith(("\n", "\r")) else (pf.newline or "\n")
            write_text(pf.path, pf.raw_text + prefix + f"{key}{sep}{raw_tok}" + (pf.newline or "\n"),
                       pf.encoding)
        from .parsers import parse_file
        fresh = parse_file(pf.path)
        if fresh.error and not fresh.fields:
            restore(entry)
            return AddResult(False, f"写入后回读失败，已自动还原：{fresh.error}")
        return AddResult(True, f"已追加 {key} = {value}，写入前已备份", entry)
    except Exception as e:
        restore(entry)
        return AddResult(False, f"追加失败，已自动还原：{e}")
