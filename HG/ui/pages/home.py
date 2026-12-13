"""开始页：拖拽入口、能力说明、最近项目。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from ..theme import palette
from ..widgets.common import Card, DropArea, button, hline, icon, label, tag


class FeatureCard(Card):
    def __init__(self, icon_name, title, desc, tone="primary", parent=None):
        super().__init__(parent, soft=True, padding=16)
        c = palette()
        row = self.row(12)
        ic = QLabel()
        ic.setPixmap(icon(icon_name, c[tone], 22).pixmap(22, 22))
        ic.setFixedWidth(26)
        row.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(3)
        t = QLabel(title)
        t.setProperty("tone", "heading")
        d = QLabel(desc)
        d.setWordWrap(True)
        d.setProperty("tone", "desc")
        col.addWidget(t)
        col.addWidget(d)
        row.addLayout(col, 1)
        self.body.addStretch(1)


class HomePage(QWidget):
    dropped = Signal(str)
    goto = Signal(str)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }"
                            "QWidget { background: transparent; }")
        outer.addWidget(scroll)
        self.content = QWidget()
        scroll.setWidget(self.content)
        self.v = QVBoxLayout(self.content)
        self.v.setContentsMargins(34, 28, 34, 32)
        self.v.setSpacing(20)
        self._build()

    def _build(self):
        head = QHBoxLayout()
        hc = QVBoxLayout()
        hc.setSpacing(6)
        hc.addWidget(label("让游戏回到「好玩」的部分", "title"))
        hc.addWidget(label("拖入游戏，HG 找出能改的本地数据；看不懂的就直说，不硬凑。", "subtitle"))
        head.addLayout(hc, 1)
        head.addStretch()
        head.addWidget(tag("仅供学习使用", "purple"), 0, Qt.AlignTop)
        self.v.addLayout(head)

        big = Card(padding=10)
        self.drop = DropArea()
        big.body.addWidget(self.drop)
        self.drop.dropped.connect(self.dropped.emit)
        self.v.addWidget(big)

        grid = QGridLayout()
        grid.setSpacing(14)
        feats = [
            ("scan", "整目录能力探测", "从 exe 出发扩展扫描，导入表 / 特征串判断引擎，列出真正能读能写的文件", "primary"),
            ("zap", "运行时数值", "金币 / 阳光只在内存里？按当前值扫描、变化后收敛、写入新值，不改 exe 不注入", "amber"),
            ("save", "写前自动备份", "任何改动先做快照，写完回读校验，出问题自动还原", "green"),
            ("shield", "守住边界", "遇到 DRM、反作弊、联网校验组件主动拒绝；不支持就给手工路径", "purple"),
        ]
        for i, (ico, t, d, tone) in enumerate(feats):
            grid.addWidget(FeatureCard(ico, t, d, tone), i // 2, i % 2)
        self.v.addLayout(grid)

        self.recent_card = Card(padding=18)
        self.v.addWidget(self.recent_card)
        self._refresh_recent()

        foot = QLabel("HG · 本地单机数据修改工具 · 不联网、不上传、不碰 DRM 与反作弊 · 使用前请自行备份")
        foot.setProperty("role", "muted")
        foot.setWordWrap(True)
        foot.setAlignment(Qt.AlignCenter)
        self.v.addWidget(foot)
        self.v.addStretch(1)

    def _refresh_recent(self):
        lay = self.recent_card.body
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                self._drop(item.widget())
            elif item.layout():
                self._clear(item.layout())
        r = self.recent_card.row()
        r.addWidget(label("最近使用", "h3"), 1)
        lay.addSpacing(2)
        recent = [p for p in self.cfg.get("recent", []) if os.path.exists(p)][:5]
        if not recent:
            empty = label("还没有记录。拖入一个游戏目录后，这里会保留快捷入口。", "muted")
            self.recent_card.body.addWidget(empty)
            return
        for p in recent:
            row = QHBoxLayout()
            row.setSpacing(10)
            ic = QLabel()
            ic.setPixmap(icon("folder", C_PRIMARY(), 17).pixmap(17, 17))
            row.addWidget(ic)
            nm = QLabel(os.path.basename(p.rstrip("\\/")) or p)
            nm.setStyleSheet("font-size: 13px;")
            row.addWidget(nm, 1)
            short = "…/" + "/".join(p.replace("\\", "/").rstrip("/").split("/")[-2:])
            path = QLabel(short)
            path.setProperty("tone", "muted_tiny")
            path.setWordWrap(True)
            path.setToolTip(p)
            row.addWidget(path, 2)
            b = button("打开", "chevron", tip=p)
            b.setFixedWidth(78)
            b.clicked.connect(lambda _, x=p: self.dropped.emit(x))
            row.addWidget(b)
            self.recent_card.body.addLayout(row)

    def _clear(self, layout):
        while layout.count():
            it = layout.takeAt(0)
            if it.widget():
                self._drop(it.widget())
            elif it.layout():
                self._clear(it.layout())

    def _drop(self, w):
        w.hide()
        w.setParent(None)
        w.deleteLater()

    def refresh(self):
        self._refresh_recent()
        self.drop.refresh_colors()

    def refresh_theme(self):
        self.drop.refresh_colors()


def C_PRIMARY():
    from PySide6.QtWidgets import QApplication
    from ..widgets.common import C
    return C("primary")
