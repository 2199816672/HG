"""PopCap / SexyFramework 的 .pak 资源容器只读解析。

植物大战僵尸及大量 PopCap 系游戏用这个格式：整包逐字节 XOR 0xF7，
头部 BE magic 0xC04AC0BA，随后是所有文件的索引表（名字 / 大小 / FILETIME），
索引以 0x80 结束，之后才是连续的数据区。

HG 只做只读清点：这类包里几乎全是贴图、音频、字体和编译过的粒子/动画，
不含玩家关心的数值。把它列成「可改字段」是误导，所以这里明确给出构成统计，
让报告页能诚实说明「数值不在这个包里」。
"""
from __future__ import annotations

import os
import struct
from collections import Counter

MAGIC = 0xC04AC0BA
XOR_KEY = 0xF7
MAX_INDEX_BYTES = 8 * 1024 * 1024

TEXT_EXTS = (".json", ".xml", ".ini", ".cfg", ".conf", ".csv", ".txt",
             ".yaml", ".yml", ".toml", ".sav", ".dat")


def _xor(data: bytes) -> bytes:
    return bytes(b ^ XOR_KEY for b in data)


def is_popcap_pak(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = _xor(f.read(8))
        return len(head) == 8 and struct.unpack_from(">I", head, 0)[0] == MAGIC
    except OSError:
        return False


def is_unreal_pak(path: str) -> bool:
    """Unreal pak 的 magic 在文件尾部的 footer 里（0x5A6F12E1）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 512))
            tail = f.read()
        return struct.pack("<I", 0x5A6F12E1) in tail
    except OSError:
        return False


def inspect(path: str, max_bytes: int = MAX_INDEX_BYTES) -> dict:
    """只读取索引区，返回包内构成统计。绝不修改原文件。"""
    out = {"format": "PopCap Pak", "entries": 0, "exts": {}, "text_entries": [],
           "size": 0, "data_size": 0, "error": "", "numeric_config": False}
    try:
        size = os.path.getsize(path)
        out["size"] = size
        with open(path, "rb") as f:
            blob = _xor(f.read(min(size, max_bytes)))
        if len(blob) < 8 or struct.unpack_from(">I", blob, 0)[0] != MAGIC:
            out["error"] = "不是可识别的 PopCap Pak"
            return out
        i = 8
        entries: list[tuple[str, int]] = []
        while i < len(blob) - 13:
            flag = blob[i]
            if flag & 0x80:
                i += 1
                break
            ln = blob[i + 1]
            j = i + 2 + ln
            if j + 12 > len(blob):
                break
            raw_name = blob[i + 2:i + 2 + ln]
            try:
                name = raw_name.decode("gb18030")
            except UnicodeDecodeError:
                name = raw_name.decode("latin1")
            sz = struct.unpack_from("<I", blob, j)[0]
            entries.append((name, sz))
            i = j + 12
        out["entries"] = len(entries)
        out["index_bytes"] = i
        out["data_size"] = sum(s for _, s in entries)
        exts = Counter()
        for name, sz in entries:
            low = name.lower()
            ext = "." + low.rsplit(".", 1)[-1] if "." in low else "(无扩展名)"
            if low.endswith(".compiled"):
                ext = ".compiled"
            exts[ext] += 1
            if low.endswith(TEXT_EXTS) and sz < 4 * 1024 * 1024:
                out["text_entries"].append({"name": name, "size": sz})
        out["exts"] = dict(exts.most_common(12))
        # 只有包内存在像配置一样的文本，才值得进一步看
        out["numeric_config"] = any(
            any(k in e["name"].lower() for k in ("plant", "zombie", "level", "lawn",
                                                  "challenge", "store", "config", "balance"))
            for e in out["text_entries"])
        if i + out["data_size"] != size:
            out["error"] = "索引与数据区大小不一致，可能是改版容器；HG 不做猜测性改写"
    except Exception as e:
        out["error"] = f"清点失败：{type(e).__name__}: {e}"
    return out


def describe(info: dict) -> str:
    """给报告页的一段人话。"""
    if info.get("error"):
        return info["error"]
    exts = info.get("exts", {})
    main = "、".join(f"{k} {v} 个" for k, v in list(exts.items())[:5])
    text = len(info.get("text_entries", []))
    return (f"已清点包内 {info.get('entries', 0):,} 个文件（{main}），"
            f"其中文本文件 {text} 个。这些是贴图、音频、字体与编译过的动画/粒子数据，"
            f"没有可修改的数值配置；游戏的数值写在 exe 或内存里。")
