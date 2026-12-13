"""可复用的现代化 UI 组件。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer, Signal, QSize
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QWheelEvent
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QTableWidget,
                               QVBoxLayout, QWidget, QGraphicsDropShadowEffect,
                               QAbstractItemView, QHeaderView)

from ..icons import icon
from ..theme import palette


def C(name: str) -> str:
    return palette(getattr(QApplication.instance(), "_hg_dark", False))[name]


class NoWheelComboBox(QComboBox):
    """滚轮悬停时不切换选项；弹层样式直接挂到 view，避免主题切换后发黑。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._apply_popup_style()
        self.view().setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)

    def wheelEvent(self, e: QWheelEvent):
        e.ignore()

    def _apply_popup_style(self):
        c = palette()
        self.view().setStyleSheet(f"""
            QListView {{ background: {c['card']}; color: {c['text']};
                        border: 1px solid {c['border_strong']}; border-radius: 8px;
                        padding: 4px; outline: none; }}
            QListView::item {{ background: transparent; color: {c['text']};
                              min-height: 26px; padding: 4px 10px; border-radius: 5px; }}
            QListView::item:hover {{ background: {c['primary_soft']}; color: {c['primary_deep']}; }}
            QListView::item:selected {{ background: {c['primary']}; color: #FFFFFF; }}
            QListView::item:disabled {{ color: {c['muted']}; }}
        """)

    def refresh_theme(self):
        self._apply_popup_style()


class NoWheelDoubleSpinBox(QDoubleSpinBox):
    """滚轮悬停时不改数值；避免调速度时误触。"""

    def wheelEvent(self, e: QWheelEvent):
        e.ignore()


def button(text: str = "", icon_name: str = "", variant: str = "",
           parent=None, tip: str = "") -> QPushButton:
    b = QPushButton(text, parent)
    if variant:
        b.setProperty("variant", variant)
    if icon_name:
        b.setIcon(icon(icon_name, C("text_soft"), 17))
        b.setIconSize(QSize(17, 17))
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def icon_button(name: str, tip: str = "", parent=None, color: str = "") -> QPushButton:
    b = QPushButton("", parent)
    b.setProperty("iconbtn", "true")
    b.setIcon(icon(name, color or C("text_soft"), 18))
    b.setIconSize(QSize(18, 18))
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(32, 32)
    return b


class Card(QFrame):
    def __init__(self, parent=None, soft=False, padding=18):
        super().__init__(parent)
        self.setProperty("card", "soft" if soft else "true")
        self._pad = padding
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(padding, padding, padding, padding)
        self._layout.setSpacing(12)
        # 扁平设计：靠 1px 边框和留白区分层次，不用逐个卡片挂阴影效果
        # （大量 QGraphicsEffect 会拖慢重绘，在无边框窗口下还可能引发渲染异常）

    @property
    def body(self) -> QVBoxLayout:
        return self._layout

    def row(self, spacing=10) -> QHBoxLayout:
        r = QHBoxLayout()
        r.setSpacing(spacing)
        r.setContentsMargins(0, 0, 0, 0)
        self._layout.addLayout(r)
        return r


def label(text: str, role: str = "") -> QLabel:
    l = QLabel(text)
    if role:
        l.setProperty("role", role)
    return l


def muted(text: str) -> QLabel:
    l = label(text)
    l.setProperty("tone", "muted_text")
    return l


def tag(text: str, tone: str = "primary") -> QLabel:
    l = QLabel(text)
    l.setProperty("tone", tone)
    l.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return l


def hline() -> QFrame:
    f = QFrame()
    f.setProperty("line", "true")
    f.setFixedHeight(1)
    return f


class DropArea(QFrame):
    """支持拖入 exe / 目录，也支持点击选择。"""
    dropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(238)
        self._hover = False
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(8)
        self._ico = QLabel()
        self._ico.setAlignment(Qt.AlignCenter)
        self._ico.setPixmap(icon("folder", C("primary"), 52, 1.5).pixmap(52, 52))
        lay.addWidget(self._ico)
        lay.addWidget(label("把游戏 exe 或游戏文件夹拖到这里", "h2"))
        sub = label("也可以点击选择 · HG 会自动扩展到整个游戏目录", "muted")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        self._hint = label("支持明文配置与存档；金币等运行时数值请用「内存修改」页", "muted")
        self._hint.setWordWrap(True)
        self._hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._hint)
        self._apply_style()

    def _apply_style(self):
        bg = C("primary_soft") if self._hover else C("card2")
        border = C("primary") if self._hover else C("border_strong")
        self.setStyleSheet(
            f"QFrame {{ background: {bg}; border: 2px dashed {border}; border-radius: 16px; }}"
            f"QLabel {{ background: transparent; border: none; }}")

    def refresh_colors(self):
        self._ico.setPixmap(icon("folder", C("primary"), 52, 1.5).pixmap(52, 52))
        self._apply_style()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            self._hover = True
            self._apply_style()
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._hover = False
        self._apply_style()

    def dropEvent(self, e):
        self._hover = False
        self._apply_style()
        urls = e.mimeData().urls()
        if urls:
            p = urls[0].toLocalFile()
            if p:
                self.dropped.emit(p)
        e.acceptProposedAction()

    def mousePressEvent(self, e):
        path = QFileDialog.getExistingDirectory(self, "选择游戏根目录")
        if not path:
            exe, _ = QFileDialog.getOpenFileName(self, "或选择游戏主程序", "", "可执行文件 (*.exe)")
            path = exe
        if path:
            self.dropped.emit(path)


class ModernTable(QTableWidget):
    def __init__(self, parent=None, headers=None):
        super().__init__(parent)
        self.setColumnCount(len(headers or []))
        if headers:
            self.setHorizontalHeaderLabels(headers)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setShowGrid(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(38)
        self.horizontalHeader().setHighlightSections(False)
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def fit(self, stretches: list[int]):
        h = self.horizontalHeader()
        for i, mode in enumerate(stretches):
            h.setSectionResizeMode(i, QHeaderView.Stretch if mode else QHeaderView.ResizeToContents)

    def set_column_ratios(self, ratios: list[float]):
        """按可用宽度比例分配列，避免列被挤出可视区域。"""
        self._ratios = ratios
        h = self.horizontalHeader()
        for i in range(self.columnCount()):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
        self._apply_ratios()

    def _apply_ratios(self):
        ratios = getattr(self, "_ratios", None)
        if not ratios:
            return
        w = self.viewport().width()
        if w < 240:
            return
        total = sum(ratios)
        for i, r in enumerate(ratios[:self.columnCount()]):
            self.setColumnWidth(i, max(56, int(w * r / total)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_ratios()


class Toast(QFrame):
    """轻量浮动提示，出现在窗口底部。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.setProperty("card", "true")
        self.setStyleSheet(
            f"QFrame {{ background: {C('card')}; border: 1px solid {C('border_strong')};"
            f" border-radius: 12px; }} QLabel {{ background: transparent; border: none; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(10)
        self._ico = QLabel()
        lay.addWidget(self._ico)
        self._text = QLabel()
        self._text.setWordWrap(True)
        lay.addWidget(self._text)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_msg(self, text: str, tone: str = "info", ms: int = 3600):
        colors = {"info": "primary", "ok": "green", "warn": "amber", "err": "coral"}
        ico = {"info": "info", "ok": "check", "warn": "alert", "err": "alert"}
        col = C(colors.get(tone, "primary"))
        self._ico.setPixmap(icon(ico.get(tone, "info"), col, 18).pixmap(18, 18))
        self._text.setText(text)
        self._text.setStyleSheet(f"color: {C('text')}; border: none; background: transparent;")
        self.setStyleSheet(f"QFrame {{ background: {C('card')};"
                           f" border: 1px solid {C('border_strong')}; border-radius: 12px; }}"
                           f" QLabel {{ background: transparent; border: none; }}")
        self.adjustSize()
        self.setFixedWidth(min(560, self.parent().width() - 60))
        self.adjustSize()
        self.move((self.parent().width() - self.width()) // 2,
                  self.parent().height() - self.height() - 28)
        self.raise_()
        self.show()
        self._timer.start(ms)


class RingProgress(QWidget):
    """环形进度，用于扫描页。"""
    def __init__(self, parent=None, size=112):
        super().__init__(parent)
        self._value = 0
        self._size = size
        self.setFixedSize(size, size)

    def setValue(self, v: int):
        self._value = max(0, min(100, v))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = self._size
        pen = QPen(QColor(C("border")))
        pen.setWidth(9)
        p.setPen(pen)
        p.drawArc(7, 7, s - 14, s - 14, 90 * 16, 360 * 16)
        if self._value > 0:
            pen = QPen(QColor(C("primary")))
            pen.setWidth(9)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(7, 7, s - 14, s - 14, 90 * 16, -int(360 * 16 * self._value / 100))
        p.setPen(QColor(C("text")))
        f = QFont()
        f.setPointSize(19)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, f"{self._value}%")
        p.end()
