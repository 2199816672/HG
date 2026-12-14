"""可复用的现代化 UI 组件。"""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, QSize
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QBrush, QWheelEvent
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QSpinBox, QTableWidget,
                               QVBoxLayout, QWidget, QGraphicsDropShadowEffect,
                               QAbstractItemView, QHeaderView)

from ..icons import icon
from ..theme import palette


def C(name: str) -> str:
    return palette(getattr(QApplication.instance(), "_hg_dark", False))[name]


class NoWheelComboBox(QComboBox):
    """滚轮不切换选项；弹层统一着色、单层边框，并始终贴在组合框旁。"""

    MAX_ITEMS = 12          # 最多同时显示 12 项，其余滚动
    MAX_HEIGHT = 380
    MAX_WIDTH = 480

    def __init__(self, parent=None):
        super().__init__(parent)
        self._apply_popup_style()
        self.view().setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def wheelEvent(self, e: QWheelEvent):
        e.ignore()

    def showPopup(self):
        super().showPopup()
        popup = self._popup_container()
        if popup is None:
            return
        self._paint_popup(popup)
        self._guard_scrollers(popup)
        # Qt 私有容器默认关掉 view 的滚动条、改用底部系统滚动提示条；
        # 这里换回主题化滚动条，长列表也不会出现灰白横线 / 小三角。
        self.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._place_popup(popup)

    def eventFilter(self, obj, ev):
        """系统滚动提示条由 Qt 私有类自绘，隐藏会被重新显示，只能吞掉绘制。"""
        if (obj is not None and obj is not self
                and obj.metaObject().className() == "QComboBoxPrivateScroller"
                and ev.type() == QEvent.Paint):
            return True
        return super().eventFilter(obj, ev)

    def _guard_scrollers(self, popup):
        for ch in popup.findChildren(QWidget):
            if ch.metaObject().className() != "QComboBoxPrivateScroller":
                continue
            ch.installEventFilter(self)
            ch.setAutoFillBackground(False)
            ch.setAttribute(Qt.WA_TranslucentBackground, True)
            ch.setStyleSheet("background: transparent; border: none;")
            ch.update()

    def _popup_container(self):
        """弹层容器是独立顶层窗口，只有弹出后才存在，且不会继承主窗口样式。"""
        view = self.view()
        popup = view.window()
        if popup is None or popup is self:
            return None
        # 未弹出时 view.window() 是主窗口，绝不能误给它上弹层样式。
        if popup.metaObject().className() != "QComboBoxPrivateContainer":
            return None
        return popup

    def _paint_popup(self, popup):
        c = palette()
        # 容器本身必须显式着色：否则它按系统深色绘制，列表周围就出现黑框。
        # 同时设置 palette + StyledBackground，兼容不认私有类选择器的 Qt/系统主题。
        pg = popup.palette()
        pg.setColor(QPalette.Window, QColor(c["card"]))
        pg.setColor(QPalette.WindowText, QColor(c["text"]))
        popup.setPalette(pg)
        popup.setAutoFillBackground(True)
        popup.setAttribute(Qt.WA_StyledBackground, True)
        popup.setGraphicsEffect(None)
        # 只有容器画边框，view 不画，避免出现双层边框与底部多余横线。
        popup.setStyleSheet(f"""
            QComboBoxPrivateContainer {{
                background: {c['card']}; color: {c['text']};
                border: 1px solid {c['border_strong']};
                border-radius: 9px; margin: 0px; padding: 0px;
            }}
        """)

    def _place_popup(self, popup):
        """容器默认按全部条目算高度，接近整屏时 Qt 会把弹层甩到屏幕顶部。

        这里把高度压到可控范围后重新定位到组合框正下方（下方不够才向上），
        修掉「下拉框飘走」，同时不会裁掉最后一项。
        """
        view = self.view()
        row = view.sizeHintForRow(0) if self.count() else 26
        row = max(24, min(40, row))
        height = min(self.MAX_HEIGHT, min(self.count(), self.MAX_ITEMS) * row + 12)
        width = max(self.width(), min(popup.width(), self.MAX_WIDTH))

        # 清掉上一轮可能残留的固定尺寸约束
        popup.setMinimumSize(0, 0)
        popup.setMaximumSize(16777215, 16777215)

        bottom = self.mapToGlobal(self.rect().bottomLeft())
        top = self.mapToGlobal(self.rect().topLeft())
        scr = QApplication.screenAt(bottom) or QApplication.primaryScreen()
        area = scr.availableGeometry() if scr else None
        if area is None:
            popup.setGeometry(bottom.x(), bottom.y(), width, height)
            return
        if bottom.y() + height > area.bottom() and top.y() - height >= area.top():
            y = top.y() - height
        else:
            y = min(bottom.y(), max(area.top(), area.bottom() - height))
        x = min(max(bottom.x(), area.left()), max(area.left(), area.right() - width))
        popup.setGeometry(int(x), int(y), int(width), int(height))
        # 列表铺满容器，避免选中高亮只覆盖半行宽
        self.view().setMinimumWidth(max(180, width - 6))

    def _apply_popup_style(self):
        c = palette()
        self.view().setStyleSheet(f"""
            QListView {{ background: {c['card']}; color: {c['text']};
                        border: none; border-radius: 0px; padding: 3px 2px;
                        outline: none; selection-background-color: transparent; }}
            QListView::item {{ background: transparent; color: {c['text']};
                              min-height: 27px; padding: 4px 12px;
                              border-radius: 6px; margin: 1px 3px; }}
            QListView::item:hover {{ background: {c['primary_soft']};
                                     color: {c['primary_deep']}; }}
            QListView::item:selected {{ background: {c['primary']};
                                        color: {c['on_primary_soft']}; }}
            QListView::item:disabled {{ color: {c['muted']}; }}
            QScrollBar:vertical {{ background: transparent; width: 7px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {c['border_strong']};
                                          border-radius: 3px; min-height: 32px; }}
            QScrollBar::handle:vertical:hover {{ background: {c['primary']}; }}
            QScrollBar:horizontal {{ height: 0px; background: transparent; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px; border: none; background: transparent; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent; }}
        """)
        popup = self._popup_container()
        if popup is not None:
            self._paint_popup(popup)

    def refresh_theme(self):
        self._apply_popup_style()


class NoWheelSpinBox(QSpinBox):
    """滚轮悬停时不改数值；滚动设置页不会误改配置。"""

    def wheelEvent(self, e: QWheelEvent):
        e.ignore()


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
        # 主按钮是渐变底，图标必须跟随渐变上的文字色，否则浅色主题下看不清
        b.setIcon(icon(icon_name, C("on_primary") if variant == "primary"
                       else C("text_soft"), 17))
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
