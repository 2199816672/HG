"""异步扫描与解析工作线程（QObject + QThread 模式）。"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, Signal, Slot

from .models import CapabilityReport, ParsedFile
from .parsers import parser_for
from .popcap_pak import is_popcap_pak
from .rpg_engine import detect_rpg_maker
from .probe import (SKIP_DIRS, build_why_not, detect_engines,
                    discover_save_locations, find_helper_tools, inspect_containers)
from .safety import check_risks
from .semantics import file_role

MAX_FILES = 120_000
MAX_DEPTH = 9
MAX_FILE_BYTES = 32 * 1024 * 1024
CANDIDATE_LIMIT = 240

GOOD_NAME_HINTS = (
    "save", "config", "setting", "option", "player", "data", "item",
    "stats", "inventory", "game", "user", "profile", "progress", "local",
    "存档", "配置", "数据", "角色",
)


def resolve_target(target: str) -> tuple[str, str]:
    """把拖入项解析成 (游戏根目录, 主 exe)。"""
    target = os.path.abspath(target.strip().strip('"'))
    if os.path.isfile(target):
        root = os.path.dirname(target)
        exe = target if target.lower().endswith(".exe") else ""
    else:
        root = target
        exe = ""
    if not exe and os.path.isdir(root):
        base = os.path.basename(root.rstrip("\\/")).lower()
        found = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if d.lower() not in SKIP_DIRS and not d.lower().endswith("_data")]
            depth = dirpath[len(root):].count(os.sep)
            if depth > 2:
                dirnames[:] = []
                continue
            for fn in filenames:
                if not fn.lower().endswith(".exe"):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(p)
                except OSError:
                    size = 0
                score = 0
                low = fn.lower()
                if low.startswith(base) or base in low:
                    score += 5
                if any(k in low for k in ("game", "launch", "start", "main")):
                    score += 2
                if "_data" in dirpath.lower() or "engine" in dirpath.lower():
                    score -= 4
                score -= depth * 2
                found.append((score, size, p))
        if found:
            found.sort(reverse=True)
            exe = found[0][2]
    return root, exe


def _score_candidate(rel: str, size: int) -> float:
    low = rel.lower()
    s = 0.0
    s += sum(2.0 for k in GOOD_NAME_HINTS if k in low)
    s -= rel.count(os.sep) * 0.4
    s -= min(4.0, size / (8 * 1024 * 1024))
    if any(k in low for k in ("streamingassets", "www/data", "/save", "/saves", "/config")):
        s += 3
    if any(k in low for k in ("engine/", "plugins/", "redist/", "localization/", "lang/")):
        s -= 2
    return s


class ScanWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)

    def __init__(self, target: str, with_save_probe: bool = True,
                 exclude_dirs: list[str] | None = None):
        super().__init__()
        self.target = target
        self.with_save_probe = with_save_probe
        self.exclude_dirs = [os.path.abspath(d) for d in (exclude_dirs or []) if d]
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @Slot()
    def run(self):
        t0 = time.time()
        root, exe = resolve_target(self.target)
        report = CapabilityReport(root=root, exe=exe)
        if not os.path.isdir(root):
            report.notes.append("目标目录不存在或无法访问")
            self.finished.emit(report)
            return

        self.progress.emit(3, "正在遍历游戏目录…")
        rels: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            if self._cancel:
                break
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS
                           and os.path.abspath(os.path.join(dirpath, d)) not in self.exclude_dirs]
            if os.path.abspath(dirpath) in self.exclude_dirs:
                dirnames[:] = []
                continue
            depth = dirpath[len(root):].count(os.sep)
            if depth >= MAX_DEPTH:
                dirnames[:] = []
            for fn in filenames:
                rels.append(os.path.relpath(os.path.join(dirpath, fn), root))
                if len(rels) >= MAX_FILES:
                    break
            if len(rels) % 400 < len(filenames):
                self.progress.emit(min(30, 3 + len(rels) // 400),
                                   f"已遍历 {len(rels)} 个文件…")
            if len(rels) >= MAX_FILES:
                break
        report.scanned_files = len(rels)
        if self._cancel:
            report.notes.append("扫描已取消")
            self.finished.emit(report)
            return

        self.progress.emit(38, "正在分析引擎指纹…")
        abs_paths = [os.path.join(root, r) for r in rels]
        report.engines = detect_engines(root, exe, rels)
        report.rpg = detect_rpg_maker(root, rels, exe)
        report.risks = check_risks(root, exe, abs_paths)
        if report.blocked:
            report.notes.append("检测到受保护组件，已停止后续处理")
            report.elapsed = time.time() - t0
            self.progress.emit(100, "已按合规边界拒绝处理")
            self.finished.emit(report)
            return

        # 先探测存档位置，后面打分才能把「真正的存档」排到噪音前面
        self.progress.emit(55, "正在探测常见存档位置…")
        save_files: list[str] = []
        if self.with_save_probe:
            found = discover_save_locations(root, exe)
            report.save_locations = found
            for p in found:
                if os.path.isdir(p):
                    for dp, dns, fns in os.walk(p):
                        dns[:] = [d for d in dns if d.lower() not in SKIP_DIRS]
                        if dp[len(p):].count(os.sep) > 3:
                            dns[:] = []
                            continue
                        for fn in fns[:80]:
                            ap = os.path.join(dp, fn)
                            if parser_for(ap) and os.path.getsize(ap) <= MAX_FILE_BYTES:
                                save_files.append(ap)
                        if len(save_files) >= 80:
                            break
                elif parser_for(p):
                    save_files.append(p)
        save_files = list(dict.fromkeys(save_files))

        report.helper_tools = find_helper_tools(root, rels)
        report.container_info = inspect_containers(root, rels)
        report.why_not = build_why_not(report)

        self.progress.emit(72, "正在筛选可编辑的数据文件…")
        cands: list[tuple[float, str, int]] = []
        for rel, ap in zip(rels, abs_paths):
            kind = parser_for(rel)
            if not kind:
                continue
            if kind == "unreal":
                if not is_popcap_pak(ap):
                    report.manual_items.append(rel)
                continue
            try:
                size = os.path.getsize(ap)
            except OSError:
                continue
            if size > MAX_FILE_BYTES or size == 0:
                continue
            _role, priority, noise, _origin = file_role(ap, report)
            score = _score_candidate(rel, size) + priority * 0.5 - (30 if noise else 0)
            cands.append((score, rel, size))
        cands.sort(reverse=True)
        chosen = [os.path.join(root, r) for _, r, _ in cands[:CANDIDATE_LIMIT]]
        if len(cands) > CANDIDATE_LIMIT:
            report.notes.append(f"候选文件超过 {CANDIDATE_LIMIT} 个，已按相关度展示前 {CANDIDATE_LIMIT} 个")
        # 存档永远排在最前，且不受候选上限影响
        for p in save_files:
            if p in chosen:
                chosen.remove(p)
            chosen.insert(0, p)
        report.candidates = chosen
        report.recommended = [p for p in chosen if file_role(p, report)[1] >= 65][:10]
        report.headline = "正在解析数据文件，稍后会在这里给出「能改什么」的结论…"

        report.elapsed = time.time() - t0
        self.progress.emit(100, f"完成 · {len(report.candidates)} 个数据文件待解析")
        self.finished.emit(report)


class ParseWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)

    def __init__(self, paths: list[str], recipes_dir: str = "", report=None):
        super().__init__()
        self.paths = paths
        self.recipes_dir = recipes_dir
        self.report = report
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @Slot()
    def run(self):
        from .parsers import parse_file
        from .recipes import annotate
        from .semantics import describe_file, summarize
        parsed: list[ParsedFile] = []
        total = max(1, len(self.paths))
        for i, p in enumerate(self.paths):
            if self._cancel:
                break
            try:
                pf = parse_file(p)
            except Exception as e:
                from .models import ParsedFile as PF
                pf = PF(p, "", error=str(e))
            if pf.fields:
                annotate(pf.fields, self.recipes_dir)
                describe_file(pf, self.report)
            parsed.append(pf)
            if i % 3 == 0 or i == total - 1:
                self.progress.emit(int(100 * (i + 1) / total),
                                   f"解析 {os.path.basename(p)}  ({i + 1}/{total})")
        if self.report is not None:
            self.report.headline = summarize(parsed, self.report)
        self.finished.emit(parsed)
