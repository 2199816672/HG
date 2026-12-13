"""指针链扫描对话框：从目标地址反向找指向它的地址链。"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QTableWidgetItem, QVBoxLayout)

from ..core import memory as mem
from ..core import pointer as ptr
from .theme import palette
from .widgets.common import ModernTable, NoWheelComboBox, button, hline, label, muted


class PointerTask(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, pid: int, name: str, target: int, depth: int,
                 max_offset: int):
        super().__init__()
        self.pid, self.name = pid, name
        self.target, self.depth, self.max_offset = target, depth, max_offset
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @Slot()
    def run(self):
        s = None
        try:
            s = mem.MemorySession(self.pid, self.name)
            chains = ptr.find_chains(s, self.target, self.depth, self.max_offset,
                                     300, None, self.progress.emit,
                                     lambda: self._cancel)
            self.finished.emit(chains)
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if s:
                s.close()


class PointerDialog(QDialog):
    def __init__(self, parent, pid: int, name: str, target: int, dark: bool,
                 on_use=None):
        super().__init__(parent)
        self.pid, self.name, self.on_use = pid, name, on_use
        self.setWindowTitle("指针链解析")
        self.setMinimumSize(720, 460)
        self.chains: list[ptr.PointerChain] = []
        self.thread: QThread | None = None
        self.task: PointerTask | None = None
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)
        v.addWidget(label("反向追踪谁保存了指向该地址的指针", "h2"))
        tip = muted("逐级往外找指针，适合数值地址每次启动都变化的情况；只读内存，不改动游戏")
        tip.setWordWrap(True)
        v.addWidget(tip)
        v.addWidget(hline())

        form = QHBoxLayout()
        form.addWidget(QLabel("目标地址"))
        self.target_in = QLineEdit(f"0x{target:X}" if target else "")
        self.target_in.setPlaceholderText("0x 开头的十六进制地址")
        form.addWidget(self.target_in, 1)
        form.addWidget(QLabel("追踪层数"))
        self.depth_box = NoWheelComboBox()
        for n in (1, 2, 3):
            self.depth_box.addItem(f"{n} 级", n)
        self.depth_box.setCurrentIndex(1)
        form.addWidget(self.depth_box)
        form.addWidget(QLabel("偏移容差"))
        self.offset_box = NoWheelComboBox()
        for n in (0, 0x10, 0x100, 0x1000):
            self.offset_box.addItem(f"±{n:#x}", n)
        form.addWidget(self.offset_box)
        v.addLayout(form)

        bar = QHBoxLayout()
        self.scan_btn = button("开始追踪", "search", "primary")
        self.scan_btn.clicked.connect(self.start)
        bar.addWidget(self.scan_btn)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        bar.addWidget(self.progress, 1)
        self.status = muted("尚未开始")
        bar.addWidget(self.status, 2)
        v.addLayout(bar)

        self.table = ModernTable(headers=["指针链", "根地址", "级数"])
        self.table.set_column_ratios([0.70, 0.18, 0.12])
        self.table.doubleClicked.connect(self._use_selected)
        v.addWidget(self.table, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.use_btn = button("把目标加入候选并编辑", "edit", "primary")
        self.use_btn.setEnabled(False)
        self.use_btn.clicked.connect(self._use_selected)
        row.addWidget(self.use_btn)
        close = button("关闭")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        v.addLayout(row)

    def start(self):
        if self.thread and self.thread.isRunning():
            return
        try:
            target = int(self.target_in.text().strip(), 0)
        except ValueError:
            self.status.setText("地址格式不合法，请用 0x 开头的十六进制")
            return
        self.table.setRowCount(0)
        self.use_btn.setEnabled(False)
        self._set_busy(True)
        self.task = PointerTask(self.pid, self.name, target,
                                int(self.depth_box.currentData()),
                                int(self.offset_box.currentData()))
        self.thread = QThread()
        self.task.moveToThread(self.thread)
        self.thread.started.connect(self.task.run)
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(self._on_done)
        self.task.failed.connect(self._on_failed)
        self.task.finished.connect(self.thread.quit)
        self.task.failed.connect(self.thread.quit)
        self.thread.finished.connect(self._thread_done)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def _set_busy(self, busy: bool):
        self.scan_btn.setEnabled(not busy)
        self.target_in.setEnabled(not busy)
        self.depth_box.setEnabled(not busy)
        self.offset_box.setEnabled(not busy)

    def _on_progress(self, pct: int, text: str):
        self.progress.setValue(max(0, min(100, pct)))
        self.status.setText(text)

    def _on_failed(self, msg: str):
        self._set_busy(False)
        self.status.setText("追踪失败：" + msg)

    def _thread_done(self):
        self.thread = None
        self.task = None

    def _on_done(self, chains: list[ptr.PointerChain]):
        self._set_busy(False)
        self.chains = chains
        c = palette()
        self.table.setRowCount(len(chains))
        for i, chain in enumerate(chains):
            cells = [chain.text(), f"0x{chain.root:X}", str(len(chain.nodes))]
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setForeground(QColor(c["primary_deep"] if j == 0 else c["text"]))
                self.table.setItem(i, j, it)
        self.status.setText(f"找到 {len(chains)} 条指针链；双击一行可直接编辑目标地址")
        self.use_btn.setEnabled(bool(chains))

    def _use_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.chains):
            return
        if self.on_use:
            self.on_use(self.chains[row])
        self.accept()

    def closeEvent(self, e):
        if self.thread and self.thread.isRunning():
            if self.task:
                self.task.cancel()
            self.thread.quit()
            self.thread.wait(1200)
        e.accept()
