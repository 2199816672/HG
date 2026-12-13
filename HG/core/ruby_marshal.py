"""Ruby Marshal 4.8 读写（RPG Maker XP/VX/VX Ace 的 rxdata/rvdata/rvdata2）。

只处理 RPG Maker 会用到的标准类型；遇到未知标签明确报错，绝不猜测性改写。
对象/符号引用表按 Ruby 的规则维护，因此读回-写回可保持原有引用结构。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field


class MarshalError(Exception):
    pass


@dataclass
class RubySymbol:
    name: str

    def __hash__(self):
        return hash(("sym", self.name))


@dataclass
class RubyString:
    data: bytes
    attrs: dict[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.data, str):
            self.data = self.data.encode("utf-8")

    def text(self, encodings=("utf-8", "cp932", "gbk", "latin-1")) -> str:
        for enc in encodings:
            try:
                return self.data.decode(enc)
            except UnicodeDecodeError:
                continue
        return self.data.decode("latin-1", "replace")


@dataclass
class RubyHash:
    pairs: list[tuple[object, object]] = field(default_factory=list)
    default: object = None

    def get(self, key, default=None):
        k = _key(key)
        for a, b in self.pairs:
            if _key(a) == k:
                return b
        return default

    def set(self, key, value):
        k = _key(key)
        for i, (a, _) in enumerate(self.pairs):
            if _key(a) == k:
                self.pairs[i] = (a, value)
                return
        self.pairs.append((key, value))


@dataclass
class RubyObject:
    cls: str
    attrs: dict[str, object] = field(default_factory=dict)

    def get(self, name, default=None):
        key = name if name.startswith("@") else "@" + name
        return self.attrs.get(key, default)

    def set(self, name, value):
        key = name if name.startswith("@") else "@" + name
        self.attrs[key] = value


@dataclass
class RubyIvar:
    value: object
    attrs: dict[str, object] = field(default_factory=dict)


@dataclass
class RubyUserDef:
    cls: str
    data: bytes


@dataclass
class RubyUserMarshal:
    cls: str
    value: object


@dataclass
class RubyClass:
    name: str
    module: bool = False


@dataclass
class RubyWrapped:
    """C（子类）/ e（模块扩展）包装。"""
    tag: str
    module: str
    value: object


def _key(v):
    if isinstance(v, RubySymbol):
        return ("sym", v.name)
    if isinstance(v, RubyString):
        return ("str", v.data)
    if isinstance(v, RubyHash):
        return id(v)
    return v


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.symbols: list[str] = []
        self.objects: list[object] = []

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise MarshalError("Marshal 数据意外结束")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise MarshalError("Marshal 数据意外结束")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def r_long(self) -> int:
        c = self.byte()
        if c == 0:
            return 0
        if c > 0:
            if 4 < c < 128:
                return c - 5
            if c > 8:
                raise MarshalError(f"不支持的 long 长度 {c}")
            x = 0
            for i in range(c):
                x |= self.byte() << (8 * i)
            return x
        if -129 < c - 256 < -4:
            return c - 256 + 5
        c = 256 - c
        if c > 8:
            raise MarshalError(f"不支持的 long 长度 {c}")
        x = -1
        for i in range(c):
            x = (x & ~(0xFF << (8 * i))) | (self.byte() << (8 * i))
        return x

    def r_short(self) -> int:
        lo, hi = self.byte(), self.byte()
        return lo | (hi << 8)

    def read(self):
        tag = chr(self.byte())
        if tag == "0":
            return None
        if tag == "T":
            return True
        if tag == "F":
            return False
        if tag == "i":
            return self.r_long()
        if tag == "l":
            sign = self.byte()
            n = self.r_short()
            words = [self.r_short() for _ in range(n)]
            value = sum(w << (16 * i) for i, w in enumerate(words))
            return -value if sign == ord("-") else value
        if tag == "f":
            raw = self.take(self.r_long()).decode("ascii", "ignore")
            return {"nan": float("nan"), "inf": float("inf"),
                    "-inf": float("-inf")}.get(raw, float(raw))
        if tag == '"':
            obj = RubyString(self.take(self.r_long()))
            self.objects.append(obj)
            return obj
        if tag == ":":
            sym = RubySymbol(self._text(self.take(self.r_long())))
            self.symbols.append(sym.name)
            return sym
        if tag == ";":
            idx = self.r_long()
            if idx >= len(self.symbols):
                raise MarshalError("符号引用越界")
            return RubySymbol(self.symbols[idx])
        if tag == "@":
            idx = self.r_long()
            if idx >= len(self.objects):
                raise MarshalError("对象引用越界")
            return self.objects[idx]
        if tag == "[":
            arr: list = []
            self.objects.append(arr)
            n = self.r_long()
            for _ in range(n):
                arr.append(self.read())
            return arr
        if tag in ("{", "}"):
            h = RubyHash()
            self.objects.append(h)
            n = self.r_long()
            for _ in range(n):
                h.pairs.append((self.read(), self.read()))
            if tag == "}":
                h.default = self.read()
            return h
        if tag == "o":
            cls = self.read()
            name = cls.name if isinstance(cls, RubySymbol) else str(cls)
            obj = RubyObject(name)
            self.objects.append(obj)
            for _ in range(self.r_long()):
                k = self.read()
                key = k.name if isinstance(k, RubySymbol) else str(k)
                obj.attrs[key] = self.read()
            return obj
        if tag == "I":
            value = self.read()
            attrs = self._attrs()
            if isinstance(value, (RubyString, RubyObject, RubyIvar)):
                value.attrs.update(attrs)
                return value
            return RubyIvar(value, attrs)
        if tag == "u":
            cls = self.read()
            name = cls.name if isinstance(cls, RubySymbol) else str(cls)
            obj = RubyUserDef(name, self.take(self.r_long()))
            self.objects.append(obj)
            return obj
        if tag == "U":
            cls = self.read()
            name = cls.name if isinstance(cls, RubySymbol) else str(cls)
            obj = RubyUserMarshal(name, self.read())
            self.objects.append(obj)
            return obj
        if tag in ("c", "m"):
            cls = self.read()
            name = cls.name if isinstance(cls, RubySymbol) else str(cls)
            obj = RubyClass(name, tag == "m")
            self.objects.append(obj)
            return obj
        if tag in ("C", "e"):
            cls = self.read()
            name = cls.name if isinstance(cls, RubySymbol) else str(cls)
            obj = RubyWrapped(tag, name, self.read())
            self.objects.append(obj)
            return obj
        raise MarshalError(f"不支持的 Marshal 类型标签 {tag!r}（偏移 {self.pos - 1}）")

    def _attrs(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for _ in range(self.r_long()):
            k = self.read()
            key = k.name if isinstance(k, RubySymbol) else str(k)
            out[key] = self.read()
        return out

    @staticmethod
    def _text(data: bytes) -> str:
        for enc in ("utf-8", "cp932", "gbk", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("latin-1", "replace")


class _Writer:
    def __init__(self):
        self.out = bytearray(b"\x04\x08")
        self.symbols: dict[str, int] = {}
        self.objects: dict[int, int] = {}
        self._keep: list[object] = []   # 防止临时包装对象被 GC 后 id 复用导致引用错乱

    def byte(self, b: int):
        self.out.append(b & 0xFF)

    def w_long(self, x: int):
        if x == 0:
            self.byte(0)
        elif 0 < x < 123:
            self.byte(x + 5)
        elif -124 < x < 0:
            self.byte((x - 5) & 0xFF)
        elif x > 0:
            n = 0
            buf = bytearray()
            while x:
                buf.append(x & 0xFF)
                x >>= 8
                n += 1
            self.byte(n)
            self.out += buf
        else:
            n = 0
            buf = bytearray()
            while x:
                buf.append(x & 0xFF)
                x >>= 8
                n += 1
            self.byte((-n) & 0xFF)
            self.out += buf

    def w_symbol(self, name: str):
        if name in self.symbols:
            self.byte(ord(";"))
            self.w_long(self.symbols[name])
            return
        self.symbols[name] = len(self.symbols)
        self.byte(ord(":"))
        raw = name.encode("utf-8", "replace")
        self.w_long(len(raw))
        self.out += raw

    def _register(self, obj) -> bool:
        """返回 True 表示已经写过引用；False 表示首次出现，调用方负责写内容。"""
        oid = id(obj)
        if oid in self.objects:
            self.byte(ord("@"))
            self.w_long(self.objects[oid])
            return True
        self.objects[oid] = len(self.objects)
        self._keep.append(obj)
        return False

    def write_blob(self, data: bytes):
        self.w_long(len(data))
        self.out += data

    def write_ivar_pairs(self, attrs: dict[str, object]):
        fields = {k: v for k, v in attrs.items() if v is not None}
        self.w_long(len(fields))
        for k, v in fields.items():
            self.w_symbol(k if k.startswith("@") else "@" + k)
            self.write(v)

    def write(self, obj):
        if obj is None:
            self.byte(ord("0"))
        elif obj is True:
            self.byte(ord("T"))
        elif obj is False:
            self.byte(ord("F"))
        elif isinstance(obj, int):
            if -(1 << 31) <= obj < (1 << 31):
                self.byte(ord("i"))
                self.w_long(obj)
            else:
                self.byte(ord("l"))
                self.byte(ord("+") if obj >= 0 else ord("-"))
                x = abs(obj)
                words = []
                while x:
                    words.append(x & 0xFFFF)
                    x >>= 16
                self.byte(len(words) & 0xFF)
                self.byte((len(words) >> 8) & 0xFF)
                for w in words:
                    self.byte(w & 0xFF)
                    self.byte((w >> 8) & 0xFF)
        elif isinstance(obj, float):
            self.byte(ord("f"))
            raw = ({float("nan"): "nan", float("inf"): "inf",
                    float("-inf"): "-inf"}.get(obj, repr(obj)))
            self.write_blob(raw.encode("ascii"))
        elif isinstance(obj, str):
            self.write(RubyString(obj.encode("utf-8")))
        elif isinstance(obj, RubySymbol):
            self.w_symbol(obj.name)
        elif isinstance(obj, RubyString):
            if obj.attrs:
                self.byte(ord("I"))
                if self._register(obj):
                    return
                self.byte(ord('"'))
                self.write_blob(obj.data)
                self.write_ivar_pairs(obj.attrs)
            else:
                if self._register(obj):
                    return
                self.byte(ord('"'))
                self.write_blob(obj.data)
        elif isinstance(obj, list) or isinstance(obj, tuple):
            if self._register(obj):
                return
            self.byte(ord("["))
            self.w_long(len(obj))
            for item in obj:
                self.write(item)
        elif isinstance(obj, RubyHash):
            if self._register(obj):
                return
            self.byte(ord("}") if obj.default is not None else ord("{"))
            self.w_long(len(obj.pairs))
            for k, v in obj.pairs:
                self.write(k)
                self.write(v)
            if obj.default is not None:
                self.write(obj.default)
        elif isinstance(obj, RubyObject):
            if self._register(obj):
                return
            self.byte(ord("o"))
            self.w_symbol(obj.cls)
            self.write_ivar_pairs(obj.attrs)
        elif isinstance(obj, RubyUserDef):
            if self._register(obj):
                return
            self.byte(ord("u"))
            self.w_symbol(obj.cls)
            self.write_blob(obj.data)
        elif isinstance(obj, RubyUserMarshal):
            if self._register(obj):
                return
            self.byte(ord("U"))
            self.w_symbol(obj.cls)
            self.write(obj.value)
        elif isinstance(obj, RubyClass):
            if self._register(obj):
                return
            self.byte(ord("m") if obj.module else ord("c"))
            self.w_symbol(obj.name)
        elif isinstance(obj, RubyWrapped):
            if self._register(obj):
                return
            self.byte(ord(obj.tag))
            self.w_symbol(obj.module)
            self.write(obj.value)
        elif isinstance(obj, RubyIvar):
            if self._register(obj):
                return
            self.byte(ord("I"))
            self.write(obj.value)
            self.write_ivar_pairs(obj.attrs)
        else:
            raise MarshalError(f"无法序列化类型 {type(obj).__name__}")


def loads(data: bytes):
    if not data.startswith(b"\x04\x08"):
        raise MarshalError("不是 Ruby Marshal 4.8 数据")
    r = _Reader(data[2:])
    try:
        return r.read()
    except (IndexError, struct.error, ValueError) as e:
        raise MarshalError(f"Marshal 解析失败：{e}") from e


def dumps(obj) -> bytes:
    w = _Writer()
    w.write(obj)
    return bytes(w.out)


def is_marshal(data: bytes) -> bool:
    return data[:2] == b"\x04\x08"
