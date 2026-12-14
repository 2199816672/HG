"""分类进程选择器：应用程序 / 当前进程 / 视窗三页，真实应用图标，可筛选、可缩放。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QFileInfo
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFileIconProvider,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout)

from ..core import memory as mem
from .icons import icon
from .theme import build_qss, palette
from .widgets.common import tag


class _Icons:
    """进程图标缓存：优先 exe 文件图标，其次窗口 HICON，最后内置线性图标。"""

    def __init__(self, dark: bool):
        self.provider = QFileIconProvider()
        self.dark = dark
        self._cache: dict[str, QIcon] = {}

    def get(self, path: str = "", hwnd: int = 0, key: str = "") -> QIcon:
        ck = key or f"{path}|{hwnd}"
        if ck in self._cache:
            return self._cache[ck]
        found = QIcon()
        if path and os.path.exists(path):
            try:
                found = self.provider.icon(QFileInfo(path))
            except Exception:
                found = QIcon()
        if found.isNull() and hwnd:
            h = mem.icon_handle(hwnd)
            if h:
                try:
                    img = QImage.fromHICON(h)
                    if not img.isNull():
                        found = QIcon(QPixmap.fromImage(img))
                except Exception:
                    pass
        if found.isNull():
            found = icon("app", palette(self.dark)["text_soft"], 22, 1.6)
        self._cache[ck] = found
        return found

    def refresh_theme(self, dark: bool):
        self.dark = dark
        self._cache = {}


class ProcessPickerDialog(QDialog):
    """返回一个 mem.ProcessInfo（含 pid / name / path / title / hwnd）。"""

    def __init__(self, parent=None, dark: bool = False, hint_name: str = "",
                 show_all: bool = False):
        super().__init__(parent)
        self.setWindowTitle("进程列表 · HG")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint |
                            Qt.WindowCloseButtonHint)
        self.setStyleSheet(build_qss(dark))
        self.resize(680, 580)
        self.setMinimumSize(460, 380)
        self.dark = dark
        self.hint_name = (hint_name or "").lower()
        self.show_all = bool(show_all)
        self.icons = _Icons(dark)
        self.selected: mem.ProcessInfo | None = None
        self._groups: dict[str, list[mem.ProcessInfo | mem.WindowInfo]] = {
            "apps": [], "procs": [], "windows": []}

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.addWidget(QLabel("选择游戏进程"))
        head.addStretch(1)
        self.hint = tag("仅本地进程", "purple")
        head.addWidget(self.hint)
        v.addLayout(head)

        tip = QLabel("双击条目或点「打开」附加。默认只列出可能是游戏的进程；"
                     "找不到时勾选「显示全部程序」或手动输入 PID。")
        tip.setWordWrap(True)
        tip.setProperty("tone", "soft_small")
        v.addWidget(tip)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("输入进程名 / 窗口标题筛选，例如 PVZ")
        self.filter.textChanged.connect(self._refilter)
        v.addWidget(self.filter)

        self.show_all_box = QCheckBox("显示全部程序（含系统进程与后台软件，一般不需要）")
        self.show_all_box.setChecked(self.show_all)
        self.show_all_box.setToolTip(
            "默认隐藏系统服务、浏览器、办公与开发工具等明显不是游戏的进程。"
            "游戏不在列表里时再勾选，可在设置里改默认值。")
        self.show_all_box.stateChanged.connect(self._on_show_all)
        v.addWidget(self.show_all_box)

        self.tabs = QTabWidget()
        self.tables: dict[str, QTableWidget] = {}
        for key, title in (("apps", "应用程序"), ("procs", "当前进程"), ("windows", "视窗")):
            tbl = self._make_table()
            self.tables[key] = tbl
            self.tabs.addTab(tbl, title)
        self.tabs.setCurrentIndex(0)
        self.tabs.currentChanged.connect(lambda _: self._select_default())
        v.addWidget(self.tabs, 1)

        status = QHBoxLayout()
        self.count_lbl = QLabel("")
        self.count_lbl.setProperty("tone", "muted_text")
        status.addWidget(self.count_lbl, 1)
        v.addLayout(status)

        row = QHBoxLayout()
        row.setSpacing(8)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.reload)
        row.addWidget(refresh)
        manual = QPushButton("手动输入 PID")
        manual.clicked.connect(self._manual_pid)
        row.addWidget(manual)
        row.addStretch(1)
        self.open_btn = QPushButton("打开")
        self.open_btn.setProperty("variant", "primary")
        self.open_btn.clicked.connect(self.accept)
        row.addWidget(self.open_btn)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        v.addLayout(row)

        self.reload()
        self._select_default()

    # ------------------------------------------------------------------ build
    def _make_table(self) -> QTableWidget:
        t = QTableWidget(0, 3)
        t.setHorizontalHeaderLabels(["PID", "进程 / 程序", "窗口标题 / 路径"])
        t.verticalHeader().setVisible(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setWordWrap(False)
        t.doubleClicked.connect(lambda _: self.accept())
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        t.setColumnWidth(0, 104)
        t.setColumnWidth(1, 200)
        t.verticalHeader().setDefaultSectionSize(40)
        return t

    def reload(self):
        self._groups["apps"] = mem.list_applications()
        self._groups["procs"] = mem.list_processes()
        procs = {p.pid: p for p in self._groups["procs"]}
        wins = mem.list_windows(include_invisible=True,
                                path_map={pid: p.path for pid, p in procs.items()})
        self._groups["windows"] = wins
        if not any(self._groups.values()):
            self.count_lbl.setText("无法读取进程列表：需要 Windows 或以管理员身份运行 HG")
            return
        self._refilter()

    # ----------------------------------------------------------------- filter
    def _on_show_all(self, *_):
        self.show_all = self.show_all_box.isChecked()
        self._refilter()

    def _visible_rows(self, key: str):
        q = (self.filter.text() or "").strip().lower()
        rows = self._groups[key]
        if not self.show_all:
            rows = [r for r in rows
                    if not mem.looks_like_non_game(
                        getattr(r, "name", "") or "", getattr(r, "path", "") or "",
                        getattr(r, "title", "") or "")
                    or (getattr(r, "name", "") or "").lower() == self.hint_name]
        if q:
            rows = [r for r in rows if q in (getattr(r, "name", "") or "").lower()
                    or q in (getattr(r, "title", "") or "").lower()
                    or q in (getattr(r, "path", "") or "").lower()
                    or q in f"{getattr(r, 'pid', 0):X}".lower()]
        if self.hint_name:
            rows = sorted(rows, key=lambda r: (
                0 if (getattr(r, "name", "") or "").lower() == self.hint_name else 1,
                str(getattr(r, "title", "") or getattr(r, "name", "")).lower()))
        return rows

    def _refilter(self):
        total = 0
        for key, tbl in self.tables.items():
            rows = self._visible_rows(key)
            total += len(rows)
            tbl.setRowCount(len(rows))
            c = palette(self.dark)
            for i, r in enumerate(rows):
                pid = getattr(r, "pid", 0)
                name = getattr(r, "name", "") or "(未知进程)"
                title = getattr(r, "title", "") or getattr(r, "path", "") or "（路径不可读）"
                if key == "apps" and getattr(r, "window_count", 1) > 1:
                    title = f"{title} 和 {r.window_count - 1} 个窗口"
                ico = self.icons.get(getattr(r, "path", ""), getattr(r, "hwnd", 0),
                                     key=f"{pid}|{getattr(r, 'hwnd', 0)}|{name}")
                pid_item = QTableWidgetItem(f"{pid:08X}")
                pid_item.setIcon(ico)
                pid_item.setData(Qt.UserRole, pid)
                pid_item.setForeground(QColor(c["primary_deep"]))
                name_item = QTableWidgetItem(name)
                title_item = QTableWidgetItem(title)
                title_item.setForeground(QColor(c["muted"]))
                title_item.setToolTip(title)
                tbl.setItem(i, 0, pid_item)
                tbl.setItem(i, 1, name_item)
                tbl.setItem(i, 2, title_item)
        mode = "全部程序" if self.show_all else "已隐藏明显的非游戏程序"
        if self.hint_name:
            mode += " · 同名进程已置顶"
        self.count_lbl.setText(f"共 {total} 项 · 应用程序 / 当前进程 / 视窗 · {mode}")
        self._select_default()

    def _select_default(self):
        key = ("apps", "procs", "windows")[max(0, self.tabs.currentIndex())]
        tbl = self.tables[key]
        if tbl.rowCount() and tbl.currentRow() < 0:
            tbl.setCurrentCell(0, 0)

    def _manual_pid(self):
        raw, ok = QInputDialog.getText(self, "手动输入 PID", "进程 PID（十进制或 0x 十六进制）")
        if not ok or not raw.strip():
            return
        try:
            pid = int(raw.strip(), 0)
        except ValueError:
            pid = int(raw.strip())
        p = next((x for x in self._groups["procs"] if x.pid == pid), None)
        self.selected = p or mem.ProcessInfo(pid, f"PID {pid}")
        self.accept()

    # ----------------------------------------------------------------- result
    def accept(self):
        if self.selected is None:
            key = ("apps", "procs", "windows")[max(0, self.tabs.currentIndex())]
            tbl = self.tables[key]
            row = tbl.currentRow()
            if row >= 0 and tbl.item(row, 0):
                pid = int(tbl.item(row, 0).data(Qt.UserRole))
                hits = self._visible_rows(key)
                if row < len(hits):
                    r = hits[row]
                    name = getattr(r, "name", "") or f"PID {pid}"
                    self.selected = mem.ProcessInfo(
                        pid=pid, name=name, path=getattr(r, "path", ""),
                        title=getattr(r, "title", ""), hwnd=getattr(r, "hwnd", 0),
                        window_count=getattr(r, "window_count", 1))
        if self.selected is None:
            self.count_lbl.setText("请先在列表里选中一个进程（可双击）")
            return
        super().accept()

    def current_key(self) -> str:
        return ("apps", "procs", "windows")[max(0, self.tabs.currentIndex())]

    def refresh_theme(self, dark: bool):
        self.dark = dark
        self.setStyleSheet(build_qss(dark))
        self.icons.refresh_theme(dark)
        self._refilter()
