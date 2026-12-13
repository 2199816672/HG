"""指针链反向解析。

从「最终目标地址」出发，反向寻找哪些地址保存了指向它的指针，逐级向外扩展，
得到类似 `模块基址 → +偏移 → +偏移 → 金币地址` 的链路。
支持偏移容差：游戏里常见的指针其实存的是「目标 ± 一个固定偏移」。
纯读取内存完成，不注入代码、不修改 exe。
"""
from __future__ import annotations

import struct
from bisect import bisect_left
from dataclasses import dataclass

from . import memory as mem


@dataclass(frozen=True)
class PointerNode:
    addr: int        # 保存指针的地址
    pointee: int     # 该地址里存的指针值
    offset: int      # pointee - 下一级地址，0 表示精确指向
    typ: str

    @property
    def label(self) -> str:
        return f"0x{self.addr:X} → 0x{self.pointee:X}（{self.offset:+#x}）"


@dataclass(frozen=True)
class PointerChain:
    target: int
    nodes: tuple[PointerNode, ...]   # 从最外层基址到最靠近目标的一级

    def text(self) -> str:
        if not self.nodes:
            return f"目标 0x{self.target:X}"
        parts = [n.label for n in self.nodes]
        parts.append(f"目标 0x{self.target:X}")
        return "  →  ".join(parts)

    @property
    def root(self) -> int:
        return self.nodes[0].addr if self.nodes else self.target


MAX_CHAINS = 2000
MAX_FRONTIER = 256
CHUNK = 4 * 1024 * 1024


def _scan_pointers(session: mem.MemorySession, regs: list[tuple[int, int]],
                   targets: list[int], typ: str, max_offset: int, ptr: int,
                   progress, cancel) -> list[tuple[int, int, int, int]]:
    """扫一遍内存，找出值落在任一目标 ±max_offset 内的地址。"""
    fmt = "<" + mem.VALUE_TYPES[typ][1]
    ordered = sorted(targets)
    out: list[tuple[int, int, int, int]] = []
    done = 0
    total = sum(s for _, s in regs) or 1
    for base, size in regs:
        if cancel and cancel():
            break
        if progress:
            progress(int(90 * done / total), f"指针扫描 · 已检查 {done // 1048576} MB")
        off = 0
        while off < size:
            n = min(CHUNK, size - off)
            data = session.read(base + off, n)
            usable = len(data) // ptr * ptr
            for idx, (value,) in enumerate(struct.iter_unpack(fmt, data[:usable])):
                pos = bisect_left(ordered, value)
                best = None
                if pos < len(ordered):
                    cand = ordered[pos]
                    if abs(value - cand) <= max_offset:
                        best = cand
                if best is None and pos > 0:
                    cand = ordered[pos - 1]
                    if abs(value - cand) <= max_offset:
                        best = cand
                if best is not None:
                    out.append((base + off + idx * ptr, value, best, value - best))
                    if len(out) >= MAX_CHAINS:
                        return out
            off += n
            done += n
            if cancel and cancel():
                break
    return out


def find_chains(session: mem.MemorySession, target: int, depth: int = 2,
                max_offset: int = 0, max_results: int = 300,
                options: mem.ScanOptions | None = None,
                progress=None, cancel=None) -> list[PointerChain]:
    """反向找指针链。depth 1~3；max_offset 为允许的字节偏移。"""
    ptr = session.pointer_size()
    typ = "uint64" if ptr == 8 else "uint32"
    opts = options or mem.ScanOptions(writable=True, executable=False,
                                      copy_on_write=True, alignment=ptr)
    # 指针链扫描按指针宽度对齐，不能用调用方的对齐设置覆盖
    opts.alignment = ptr
    regs = session.regions(opts)
    frontier: list[tuple[int, tuple[PointerNode, ...]]] = [(int(target), ())]
    chains: list[PointerChain] = []
    seen: set[tuple[int, int, tuple[int, ...]]] = set()
    for level in range(max(1, min(3, int(depth)))):
        if cancel and cancel():
            break
        targets = [a for a, _ in frontier]
        if progress:
            progress(int(90 * level / max(1, depth)),
                     f"第 {level + 1} 级：追踪 {len(targets):,} 个地址")
        found = _scan_pointers(session, regs, targets, typ, int(max_offset), ptr,
                               progress, cancel)
        next_frontier: list[tuple[int, tuple[PointerNode, ...]]] = []
        path_map = dict(frontier)
        for addr, pointee, matched, offset in found:
            key = (addr, matched, tuple(n.addr for n in path_map.get(matched, ())))
            if key in seen:
                continue
            seen.add(key)
            node = PointerNode(addr, pointee, offset, typ)
            chain_nodes = (node,) + path_map.get(matched, ())
            chains.append(PointerChain(int(target), chain_nodes))
            next_frontier.append((addr, chain_nodes))
            if len(chains) >= max_results:
                break
        # 深层只追踪靠前的候选，避免指数爆炸
        frontier = next_frontier[:MAX_FRONTIER]
        if not frontier or len(chains) >= max_results:
            break
    if progress:
        progress(100, "完成")
    return chains
