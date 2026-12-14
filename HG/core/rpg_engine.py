"""RPG Maker 引擎与版本精确识别。

原则：只认「容器 magic + 引擎专属文件 + 运行时 DLL / 脚本名」这类硬证据，
绝不用 exe 里的短字符串或单纯后缀猜版本；证据不足时宁可返回 None。
"""
from __future__ import annotations

import gzip
import os
import re
from dataclasses import dataclass, field

from .ruby_marshal import is_marshal


@dataclass
class RpgEngineInfo:
    version: str                 # XP / VX / VX Ace / MV / MZ
    confidence: float
    evidence: list[str] = field(default_factory=list)
    data_dir: str = ""           # 相对根目录
    save_dir: str = ""           # 相对根目录
    save_ext: str = ""           # .rvdata2 / .rpgsave / ...
    db_ext: str = ""             # .rvdata2 / .json / ...
    encrypted_archive: str = ""
    note: str = ""

    @property
    def label(self) -> str:
        return f"RPG Maker {self.version}"


def _read_head(path: str, n: int = 4096) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _marshal_has_class(path: str, needles: tuple[bytes, ...]) -> bool:
    head = _read_head(path, 64 * 1024)
    try:
        if head[:2] == b"\x1f\x8b":
            head = gzip.decompress(_read_head(path, 8 * 1024 * 1024))[:64 * 1024]
    except OSError:
        pass
    return is_marshal(head) and any(n in head for n in needles)


def _looks_like_json_db(path: str) -> bool:
    head = _read_head(path, 4096).lstrip()
    return bool(head) and head[:1] in (b"[", b"{")


def detect_rpg_maker(root: str, names: list[str], exe: str = "") -> RpgEngineInfo | None:
    """names 为相对路径列表。只返回有硬证据支持的结果。"""
    rel = {n.replace("\\", "/").lower() for n in names}
    base = {n.rsplit("/", 1)[-1] for n in rel}
    full = lambda n: os.path.join(root, n.replace("/", os.sep))

    def has(*candidates: str) -> bool:
        return any(c in rel for c in candidates)

    def any_base(*candidates: str) -> bool:
        return any(c in base for c in candidates)

    evidence: list[str] = []

    # ---------- MZ：rmmz_* 脚本是唯一强标识 ----------
    mz_script = any(n.endswith("/js/rmmz_managers.js") or n == "js/rmmz_managers.js"
                    or n.endswith("/js/rmmz_objects.js") for n in rel)
    if mz_script:
        evidence.append("js/rmmz_managers.js / rmmz_objects.js")
    mz_sys = has("www/data/system.json", "data/system.json")
    if mz_sys:
        evidence.append("data/System.json")
    if mz_script and mz_sys:
        packaged = has("www/data/system.json")
        return RpgEngineInfo("MZ", 0.98, evidence,
                             data_dir="www/data" if packaged else "data",
                             save_dir="www/save" if packaged else "save",
                             save_ext=".rmmzsave", db_ext=".json",
                             note="MZ 存档多为 zlib(JSON)，本目录可直接读写")

    # ---------- MV：rpg_* 脚本 + JSON 数据库 ----------
    mv_script = any(n.endswith("/js/rpg_managers.js") or n == "js/rpg_managers.js"
                    or n.endswith("/js/rpg_objects.js") for n in rel)
    if mv_script:
        evidence.append("js/rpg_managers.js / rpg_objects.js")
    mv_sys = has("www/data/system.json", "data/system.json")
    if mv_sys:
        p = "www/data/system.json" if has("www/data/system.json") else "data/system.json"
        if _looks_like_json_db(full(p)):
            evidence.append("data/System.json（JSON 数据库）")
        else:
            mv_sys = False
    if mv_script and mv_sys:
        packaged = has("www/data/system.json")
        return RpgEngineInfo("MV", 0.97, evidence,
                             data_dir="www/data" if packaged else "data",
                             save_dir="www/save" if packaged else "save",
                             save_ext=".rpgsave", db_ext=".json",
                             note="MV 存档为 LZString 压缩的 JSON，本目录可解码后读写")

    # ---------- RGSS 系列：System 数据文件 magic + 对应版本运行时 ----------
    dll_map = {
        "VX Ace": ("rgss302", "rgss303", "rgss30"),
        "VX": ("rgss202", "rgss203", "rgss20"),
        "XP": ("rgss102", "rgss103", "rgss104", "rgss10"),
    }
    ext_map = {"VX Ace": ".rvdata2", "VX": ".rvdata", "XP": ".rxdata"}
    found: dict[str, list[str]] = {k: [] for k in dll_map}
    dlls = sorted(n for n in base if n.startswith("rgss") and n.endswith(".dll"))
    for dll in dlls:
        low = dll.lower()
        for ver, prefixes in dll_map.items():
            if any(low.startswith(p) for p in prefixes):
                found[ver].append(dll)

    marshal_valid: dict[str, list[str]] = {k: [] for k in dll_map}
    for ver, ext in ext_map.items():
        for n in rel:
            if not n.endswith("system" + ext):
                continue
            if _marshal_has_class(full(n), (b"RPG::System", b"RPG::Actor", b"RPG::Map")):
                marshal_valid[ver].append(n)

    # 无 DLL 时，Marshal 容器本身仍是强证据（mkxp-z 等开源运行时）
    versions = [v for v in dll_map if marshal_valid[v]]
    if len(versions) != 1:
        dll_versions = [v for v in dll_map if found[v]]
        if len(dll_versions) == 1 and dll_versions[0] in versions:
            versions = dll_versions
        elif not versions and len(dll_versions) == 1:
            # 只有 DLL 时再要一个独立证据（存档 / 加密归档 / Game.exe），避免误报
            ver = dll_versions[0]
            ext = ext_map[ver]
            extra = (any(n.rsplit("/", 1)[-1].lower().startswith("save")
                         and n.lower().endswith(ext) for n in rel)
                     or any(n.endswith((".rgssad", ".rgss2a", ".rgss3a")) for n in rel)
                     or "game.exe" in base)
            if extra:
                versions = dll_versions

    if len(versions) == 1:
        ver = versions[0]
        ev = [f"Data/System{ext_map[ver]} 为 Ruby Marshal 容器"] if marshal_valid[ver] else []
        if found[ver]:
            ev.append("运行时 " + " / ".join(found[ver][:3]))
        if marshal_valid[ver]:
            ev.append("容器内 RPG::System 类特征")
        save_ext = ext_map[ver]
        saves = [n for n in rel if n.rsplit("/", 1)[-1].lower().startswith("save")
                 and n.lower().endswith(save_ext)]
        if saves:
            ev.append("存档 " + os.path.basename(saves[0]))
        enc = next((n for n in rel if n.endswith((".rgssad", ".rgss2a", ".rgss3a"))), "")
        info = RpgEngineInfo(ver, 0.96 if marshal_valid[ver] else 0.88, ev,
                             data_dir="Data", save_dir="", save_ext=save_ext,
                             db_ext=save_ext, encrypted_archive=enc)
        if enc:
            info.note = "数据库打包在加密归档里，HG 不解密；存档本身仍可编辑"
        else:
            info.note = "存档为 Ruby Marshal，HG 可解析并安全回写"
        return info

    # 证据互相冲突 / 不足：返回 None，绝不硬凑
    return None


def is_rpg_save(path: str, info: RpgEngineInfo) -> bool:
    name = os.path.basename(path).lower()
    if info.version in ("MV", "MZ"):
        return bool(re.fullmatch(r"(file\d+|save\d+)\." + re.escape(info.save_ext[1:]), name))
    if info.version in ("XP", "VX", "VX Ace"):
        return bool(re.fullmatch(r"save\d*\." + re.escape(info.save_ext[1:]), name))
    return False
