"""解析器公共基础设施：编码探测、原文读取、JSON 精确 token 扫描。"""
from __future__ import annotations

import json
import os
from typing import Any

from ..models import Field, FieldKind, kind_of

MAX_TEXT_FILE = 24 * 1024 * 1024   # 超过 24MB 的文本不解析
CHUNK = 1 << 20


def detect_encoding(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if raw.startswith(b"\xfe\xff"):
        return "utf-16-be"
    for enc in ("utf-8", "gb18030"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def read_text(path: str) -> tuple[str, str, str]:
    """返回 (文本, 编码, 换行风格)。"""
    with open(path, "rb") as f:
        raw = f.read(MAX_TEXT_FILE + 1)
    enc = detect_encoding(raw)
    text = raw[:MAX_TEXT_FILE].decode(enc, errors="replace")
    newline = "\r\n" if "\r\n" in text[:4096] else "\n"
    return text, enc, newline


def write_text(path: str, text: str, encoding: str) -> None:
    with open(path, "wb") as f:
        f.write(text.encode(encoding, errors="replace"))


def make_field(path: str, parser: str, logical: str, value: Any,
               span: tuple[int, int] | None, **kw) -> Field:
    label = logical.split(".")[-1].split("[")[-1].rstrip("]") or logical
    fid = f"{path}::{parser}::{logical}::{span[0] if span else 0}"
    return Field(
        id=fid, source=path, parser=parser, path=logical, label=label,
        value=value, kind=kind_of(value), span=span, **kw
    )


class JsonScanner:
    """递归下降扫描 JSON，为每个标量记录精确 token 范围。

    不依赖 json.loads 的对象顺序丢失问题，且能容忍标准 JSON 的所有空白/转义。
    """

    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.n = len(text)
        self.items: list[tuple[str, Any, tuple[int, int]]] = []
        self.error = ""

    def ws(self):
        s, n = self.s, self.n
        while self.i < n and s[self.i] in " \t\r\n":
            self.i += 1

    def fail(self, msg: str):
        if not self.error:
            self.error = f"第 {self.i} 字符附近：{msg}"
        raise ValueError(self.error)

    def string(self) -> tuple[str, int, int]:
        s, n = self.s, self.n
        if self.i >= n or s[self.i] != '"':
            self.fail("期望字符串")
        start = self.i
        self.i += 1
        while self.i < n:
            c = s[self.i]
            if c == "\\":
                self.i += 2
                continue
            self.i += 1
            if c == '"':
                break
        token = s[start:self.i]
        try:
            val = json.loads(token)
        except Exception:
            val = token.strip('"')
        return val, start, self.i

    def value(self, path: str):
        self.ws()
        if self.i >= self.n:
            return
        start = self.i
        c = self.s[start]
        if c == "{":
            self.obj(path)
            return
        if c == "[":
            self.arr(path)
            return
        if c == '"':
            val, a, b = self.string()
            self.items.append((path, val, (a, b)))
            return
        # number / true / false / null
        j = self.i
        while j < self.n and self.s[j] not in " \t\r\n,]}":
            j += 1
        token = self.s[start:j]
        self.i = j
        try:
            val = json.loads(token)
        except Exception:
            self.fail(f"无法解析值 {token[:20]!r}")
            return
        self.items.append((path, val, (start, j)))

    def obj(self, path: str):
        self.i += 1  # {
        self.ws()
        if self.i < self.n and self.s[self.i] == "}":
            self.i += 1
            return
        while self.i < self.n:
            self.ws()
            key, _, _ = self.string()
            self.ws()
            if self.i >= self.n or self.s[self.i] != ":":
                self.fail("对象键后缺少冒号")
            self.i += 1
            child = f"{path}.{key}" if path else str(key)
            self.value(child)
            self.ws()
            if self.i < self.n and self.s[self.i] == ",":
                self.i += 1
                continue
            if self.i < self.n and self.s[self.i] == "}":
                self.i += 1
                return
            self.fail("对象内期望 , 或 }")

    def arr(self, path: str):
        self.i += 1  # [
        idx = 0
        self.ws()
        if self.i < self.n and self.s[self.i] == "]":
            self.i += 1
            return
        while self.i < self.n:
            self.value(f"{path}[{idx}]")
            idx += 1
            self.ws()
            if self.i < self.n and self.s[self.i] == ",":
                self.i += 1
                continue
            if self.i < self.n and self.s[self.i] == "]":
                self.i += 1
                return
            self.fail("数组内期望 , 或 ]")

    def run(self):
        try:
            self.value("")
        except (ValueError, RecursionError) as e:
            if not self.error:
                self.error = str(e)
        return self.items
