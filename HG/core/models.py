"""HG 的公共数据模型。

设计要点：解析器只负责把文件拆成 Field 列表，写入器只负责把 Edit 列表
应用回文件。Field.span 记录值在原始文本中的精确范围，写入时倒序替换，
从而最大程度保留原文件的缩进、注释、编码与换行风格。
"""
from __future__ import annotations

import dataclasses
import enum
import os
from dataclasses import dataclass, field
from typing import Any


class Capability(str, enum.Enum):
    READ = "read"          # 能读出结构
    WRITE = "write"        # 能安全写回
    VERIFIED = "verified"  # 已验证启动/校验闭环
    MANUAL = "manual"      # 只能给手工路径

    @property
    def label(self) -> str:
        return {
            "read": "可读",
            "write": "可写回",
            "verified": "已验证",
            "manual": "手工处理",
        }[self.value]


class FieldKind(str, enum.Enum):
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    STR = "str"
    OTHER = "other"


@dataclass
class Field:
    """一个可编辑的最小单元。"""
    id: str
    source: str                  # 绝对路径
    parser: str                  # 解析器名
    path: str                    # 文件内的逻辑路径，如 player.gold
    label: str                   # 面向用户显示的短名
    value: Any
    kind: FieldKind = FieldKind.OTHER
    semantic: str = ""           # 语义标签，如 currency / hp / exp
    confidence: float = 0.0      # 语义置信度 0..1
    writable: bool = True
    group: str = ""              # 分组（通常是文件名或表名）
    note: str = ""
    span: tuple[int, int] | None = None   # 文本型：值在原文中的 [start, end)
    edit_kind: str = "text"      # text | sqlite | csv | registry | binary
    locator: dict[str, Any] = field(default_factory=dict)  # 写入所需的额外定位信息
    # --- 面向用户的解释层（见 core/semantics.py）---
    display_name: str = ""       # 可读字段名，如「金币」「已选植物 #2」
    meaning: str = ""            # 这是什么
    advice: str = ""             # 改了会怎样 / 建议怎么改
    tier: str = "normal"         # recommended | normal | noise | readonly
    context: str = ""            # 人类可读的层级上下文
    origin: str = ""             # save（用户存档） | game（游戏目录）

    @property
    def tier_label(self) -> str:
        return {"recommended": "推荐", "normal": "普通", "noise": "不建议改",
                "readonly": "只读"}.get(self.tier, "普通")

    @property
    def rel_source(self) -> str:
        return os.path.basename(self.source)

    @property
    def display_value(self) -> str:
        if self.value is None:
            return "null"
        if isinstance(self.value, bool):
            return "true" if self.value else "false"
        if isinstance(self.value, (dict, list)):
            return "…"
        return str(self.value)

    @property
    def is_number(self) -> bool:
        return self.kind in (FieldKind.INT, FieldKind.FLOAT)


@dataclass
class ParsedFile:
    """一次解析的产物。"""
    path: str
    parser: str
    fields: list[Field] = field(default_factory=list)
    encoding: str = "utf-8"
    raw_text: str | None = None           # 文本型解析器保留原文
    newline: str = "\n"
    meta: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    capability: Capability = Capability.WRITE
    manual_hint: str = ""
    mtime: float = 0.0
    size: int = 0

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.fields)

    def stamp(self):
        """记录解析时文件状态，用于写入前检测缓存是否过期。"""
        try:
            st = os.stat(self.path)
            self.mtime, self.size = st.st_mtime, st.st_size
        except OSError:
            pass
        return self

    def is_stale(self) -> bool:
        if not self.mtime:
            return False
        try:
            st = os.stat(self.path)
        except OSError:
            return True
        return abs(st.st_mtime - self.mtime) > 0.0001 or st.st_size != self.size


@dataclass
class Edit:
    field_id: str
    old_value: Any
    new_value: Any
    field: Field | None = None


@dataclass
class EngineHint:
    name: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    manual_path: str = ""
    supported: bool = True


@dataclass
class RiskItem:
    name: str
    kind: str                  # drm | anticheat | online | packer
    evidence: str
    blocking: bool


@dataclass
class CapabilityReport:
    root: str
    exe: str = ""
    engines: list[EngineHint] = field(default_factory=list)
    risks: list[RiskItem] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)   # 可解析的候选文件
    manual_items: list[str] = field(default_factory=list)  # 发现但不支持的文件
    save_locations: list[str] = field(default_factory=list)
    scanned_files: int = 0
    elapsed: float = 0.0
    notes: list[str] = field(default_factory=list)
    # --- 面向用户的解释层 ---
    helper_tools: list[str] = field(default_factory=list)   # 目录内随游戏附带的辅助程序（内部识别）
    container_info: dict[str, dict] = field(default_factory=dict)  # 资源容器解析结果
    recommended: list[str] = field(default_factory=list)    # 值得优先看的文件
    headline: str = ""            # 一句话结论
    why_not: str = ""             # 为什么改不了某些东西
    rpg: Any = None               # RpgEngineInfo | None，精确识别到的 RPG Maker 版本

    @property
    def blocked(self) -> bool:
        return any(r.blocking for r in self.risks)

    @property
    def primary_engine(self) -> EngineHint:
        return self.engines[0] if self.engines else EngineHint("未识别", 0.0, ["未发现已知引擎特征"])


@dataclass
class BackupEntry:
    id: str
    created: str
    root: str
    files: list[tuple[str, str]] = field(default_factory=list)  # (原路径, 备份路径)
    reason: str = ""
    size: int = 0


def kind_of(value: Any) -> FieldKind:
    if isinstance(value, bool):
        return FieldKind.BOOL
    if isinstance(value, int):
        return FieldKind.INT
    if isinstance(value, float):
        return FieldKind.FLOAT
    if isinstance(value, str):
        return FieldKind.STR
    return FieldKind.OTHER


def coerce_value(text: str, kind: FieldKind, original: Any = None):
    """把用户输入的字符串转回原始类型，失败时抛出 ValueError。"""
    if kind == FieldKind.INT:
        v = int(text.strip())
        return v
    if kind == FieldKind.FLOAT:
        return float(text.strip())
    if kind == FieldKind.BOOL:
        t = text.strip().lower()
        if t in ("true", "1", "yes", "on", "是", "真"):
            return True
        if t in ("false", "0", "no", "off", "否", "假"):
            return False
        raise ValueError("布尔值只能是 true / false")
    return text


def serialise(value: Any, kind: FieldKind) -> str:
    """把新值序列化成能嵌回原文的文本。"""
    if kind == FieldKind.BOOL:
        return "true" if value else "false"
    if kind == FieldKind.INT:
        return str(int(value))
    if kind == FieldKind.FLOAT:
        return repr(float(value))
    if kind == FieldKind.STR:
        import json
        return json.dumps(str(value), ensure_ascii=False)
    import json
    return json.dumps(value, ensure_ascii=False)


def asdict(obj):
    return dataclasses.asdict(obj)
