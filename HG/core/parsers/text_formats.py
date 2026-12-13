"""文本型配置解析：JSON / YAML / INI / TOML / KV / XML。

所有解析都尽量给出值在原文本中的精确 span，写入时倒序替换以保留格式。
XML 使用字节偏移（edit_kind=xmlbytes），其余使用字符偏移。
"""
from __future__ import annotations

import html
import json
import os
import re
import xml.parsers.expat as expat

from .base import JsonScanner, detect_encoding, make_field, read_text
from ..models import Field, FieldKind, ParsedFile, kind_of

_LINE_KV = re.compile(r"^\s*([^=:#'\"\[\]{}]+?)\s*[=:]\s*(.*)$")
_SECTION = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")
_NUM_INT = re.compile(r"^[+-]?\d+$")
_NUM_FLOAT = re.compile(r"^[+-]?\d*\.\d+(?:[eE][+-]?\d+)?$")
_ATTR = re.compile(r"([\w:.\-]+)\s*=\s*(\"([^\"]*)\"|'([^']*)')")


def _value_and_kind(raw: str):
    """从文本片段推断值与类型，返回 (value, kind, quote_style)。"""
    t = raw.strip()
    if not t:
        return "", FieldKind.STR, ""
    if t.startswith('"') and t.endswith('"') and len(t) >= 2:
        try:
            return json.loads(t), FieldKind.STR, '"'
        except Exception:
            return t[1:-1], FieldKind.STR, '"'
    if t.startswith("'") and t.endswith("'") and len(t) >= 2:
        return t[1:-1], FieldKind.STR, "'"
    low = t.lower()
    if low in ("true", "false"):
        return low == "true", FieldKind.BOOL, ""
    if _NUM_INT.match(t):
        try:
            return int(t), FieldKind.INT, ""
        except ValueError:
            pass
    if _NUM_FLOAT.match(t):
        try:
            return float(t), FieldKind.FLOAT, ""
        except ValueError:
            pass
    if low in ("null", "none", "nil", "~"):
        return None, FieldKind.OTHER, ""
    return t, FieldKind.STR, ""


def _build_fields(path, parser, items, group=None, edit_kind="text"):
    """items: (logical, value, span, kind, locator)"""
    out = []
    for logical, value, span, kind, locator in items:
        if isinstance(value, (dict, list)):
            continue
        f = make_field(path, parser, logical, value, span)
        f.kind = kind
        f.edit_kind = edit_kind
        f.locator = locator or {}
        f.group = group or os.path.basename(path)
        out.append(f)
    return out


# ---------------------------------------------------------------- JSON
def parse_json(path: str) -> ParsedFile:
    text, enc, nl = read_text(path)
    start = len(text) - len(text.lstrip("\ufeff \t\r\n"))
    scanner = JsonScanner(text)
    items = scanner.run()
    if scanner.error or not items:
        return ParsedFile(path, "json", raw_text=text, encoding=enc, newline=nl,
                          error=scanner.error or "文件内没有可编辑的标量值")
    fields = []
    for logical, value, (a, b) in items:
        f = make_field(path, "json", logical.lstrip("."), value, (a + start, b + start))
        # span 保持绝对字符位置（scanner 从 0 开始，start 通常为 0）
        f.span = (a, b)
        f.group = os.path.basename(path)
        fields.append(f)
    return ParsedFile(path, "json", fields, enc, text, nl,
                      meta={"count": len(fields)})


# ---------------------------------------------------------------- YAML
def parse_yaml(path: str) -> ParsedFile:
    text, enc, nl = read_text(path)
    items, stack, errors = [], [], []
    pos = 0
    for line in text.splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        stripped = line.rstrip("\r\n")
        if not stripped.strip() or stripped.lstrip().startswith("#"):
            continue
        if re.match(r"^\s*-\s", stripped):
            continue
        m = re.match(r"^(\s*)([\w\-. /]+?)\s*:\s*(.*?)\s*$", stripped)
        if not m:
            continue
        indent = len(m.group(1).replace("\t", "    "))
        key = m.group(2).strip().strip('"\'')
        raw = m.group(3)
        # 去掉行内注释（不在引号内）
        quote = ""
        cut = len(raw)
        for i, ch in enumerate(raw):
            if ch in "\"'":
                quote = "" if quote == ch else (quote or ch)
            elif ch == "#" and not quote and (i == 0 or raw[i - 1].isspace()):
                cut = i
                break
        raw = raw[:cut].rstrip()
        if not raw or raw in ("|", ">", "{", "["):
            while stack and stack[-1][0] >= indent:
                stack.pop()
            stack.append((indent, key))
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        logical = ".".join([k for _, k in stack] + [key])
        a = line_start + m.start(3)
        b = a + len(raw)
        value, kind, quote_style = _value_and_kind(raw)
        items.append((logical, value, (a, b), kind,
                      {"quote": quote_style}))
        stack.append((indent, key))
    fields = _build_fields(path, "yaml", items)
    return ParsedFile(path, "yaml", fields, enc, text, nl,
                      error="" if fields else "未找到可编辑的键值行",
                      meta={"count": len(fields)})


# ---------------------------------------------------------------- INI / TOML / KV
def parse_kv(path: str, dialect: str = "ini") -> ParsedFile:
    text, enc, nl = read_text(path)
    items, section = [], ""
    pos = 0
    comment_chars = "#;" if dialect in ("ini", "toml") else "#;//"
    for line in text.splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        stripped = line.rstrip("\r\n")
        if not stripped.strip():
            continue
        sm = _SECTION.match(stripped)
        if sm and dialect != "kv":
            section = sm.group(1).strip()
            continue
        if stripped.lstrip().startswith(tuple(comment_chars)):
            continue
        m = _LINE_KV.match(stripped)
        if not m:
            continue
        key = m.group(1).strip().strip('"\'')
        raw = m.group(2).rstrip()
        if not key or not raw:
            continue
        # 去掉行内注释（不在引号内），INI 的 ; 注释
        quote, cut = "", len(raw)
        for i, ch in enumerate(raw):
            if ch in "\"'":
                quote = "" if quote == ch else (quote or ch)
            elif ch in ";#" and not quote and (i == 0 or raw[i - 1].isspace()):
                cut = i
                break
        raw = raw[:cut].rstrip()
        if not raw or raw.startswith(("[", "{")):
            continue
        a = line_start + m.start(2)
        b = a + len(raw)
        value, kind, quote_style = _value_and_kind(raw)
        logical = f"{section}.{key}" if section else key
        items.append((logical, value, (a, b), kind,
                      {"quote": quote_style, "dialect": dialect}))
    fields = _build_fields(path, dialect, items)
    return ParsedFile(path, dialect, fields, enc, text, nl,
                      error="" if fields else "未找到可编辑的键值行")


# ---------------------------------------------------------------- XML
def parse_xml(path: str) -> ParsedFile:
    with open(path, "rb") as f:
        raw = f.read(24 * 1024 * 1024)
    enc = detect_encoding(raw)
    text = raw.decode(enc, errors="replace")
    fields: list[Field] = []
    stack: list[dict] = []
    sibling: dict[int, dict] = {}
    errors: list[str] = []

    def tag_end(idx: int) -> int:
        quote = b""
        i = idx
        while i < len(raw):
            c = raw[i:i + 1]
            if c in (b'"', b"'"):
                quote = b"" if quote == c else (quote or c)
            elif c == b">" and not quote:
                return i + 1
            elif c == b"<" and i > idx and not quote:
                return i
            i += 1
        return len(raw)

    def start(name, attrs):
        idx = parser.CurrentByteIndex
        depth = len(stack)
        counts = sibling.setdefault(depth, {})
        counts[name] = counts.get(name, 0) + 1
        key = name if counts[name] == 1 else f"{name}[{counts[name]}]"
        logical = ".".join([s["key"] for s in stack] + [key])
        node = {"key": key, "logical": logical, "start": idx,
                "end_tag": tag_end(idx), "has_child": False,
                "attrs": attrs, "name": name}
        if stack:
            stack[-1]["has_child"] = True
        stack.append(node)

    def end(name):
        if not stack:
            return
        node = stack.pop()
        end_idx = parser.CurrentByteIndex
        if end_idx <= node["start"]:      # 自闭合标签
            return
        # 属性
        tag_bytes = raw[node["start"]:node["end_tag"]]
        for am in re.finditer(rb"([\w:.\-]+)\s*=\s*(b?\"([^\"]*)\"|'([^']*)')", tag_bytes):
            va = node["start"] + am.start(3) if am.group(3) is not None else node["start"] + am.start(4)
            vb = va + len(am.group(3) if am.group(3) is not None else am.group(4))
            key = am.group(1).decode("ascii", "replace")
            value = (am.group(3) if am.group(3) is not None else am.group(4)).decode(enc, "replace")
            v, k, _ = _value_and_kind(value)
            f = make_field(path, "xml", f"{node['logical']}@{key}", v, (va, vb))
            f.kind = k
            f.edit_kind = "xmlbytes"
            f.locator = {"xml": "attr"}
            f.group = os.path.basename(path)
            fields.append(f)
        # 文本内容
        if not node["has_child"]:
            content = raw[node["end_tag"]:end_idx]
            if content.strip() and b"<" not in content:
                lead = len(content) - len(content.lstrip())
                trail = len(content) - len(content.rstrip())
                va = node["end_tag"] + lead
                vb = end_idx - trail
                try:
                    decoded = html.unescape(raw[va:vb].decode(enc))
                except Exception:
                    decoded = raw[va:vb].decode(enc, "replace")
                v, k, _ = _value_and_kind(decoded)
                f = make_field(path, "xml", node["logical"], v, (va, vb))
                f.kind = k
                f.edit_kind = "xmlbytes"
                f.locator = {"xml": "text"}
                f.group = os.path.basename(path)
                fields.append(f)

    parser = expat.ParserCreate()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as e:
        return ParsedFile(path, "xml", raw_text=text, encoding=enc,
                          error=f"XML 格式错误：{e}")
    return ParsedFile(path, "xml", fields, enc, text, "\n",
                      error="" if fields else "XML 中没有可编辑的文本或属性值",
                      meta={"count": len(fields)})
