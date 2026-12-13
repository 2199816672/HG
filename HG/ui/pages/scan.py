"""扫描页：进度、能力报告、合规提示、手工路径。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QScrollArea, QVBoxLayout,
                               QWidget, QGridLayout, QSizePolicy, QTableWidgetItem as QTableItem)

from ...core.models import CapabilityReport, RiskItem
from ...core.parsers import PARSER_LABELS, parser_for
from ...core.safety import BLOCK_MESSAGE
from ...core.semantics import file_role
from ..theme import palette
from ..widgets.common import (Card, RingProgress, button, hline, icon, label,
                              tag, ModernTable)


class MetricCard(Card):
    def __init__(self, title, value, tone="primary", parent=None):
        super().__init__(parent, soft=True, padding=14)
        t = QLabel(title)
        t.setProperty("role", "muted")
        v = QLabel(str(value))
        v.setProperty("tone", "value")
        v.setProperty("v", tone)
        self.body.addWidget(t)
        self.body.addWidget(v)
        self._value = v

    def set_value(self, v):
        self._value.setText(str(v))


class ScanPage(QWidget):
    rescan = Signal()
    cancel = Signal()
    goto = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(self.scroll)
        self.content = QWidget()
        self.content.setStyleSheet("background: transparent;")
        self.scroll.setWidget(self.content)
        self.v = QVBoxLayout(self.content)
        self.v.setContentsMargins(34, 28, 34, 32)
        self.v.setSpacing(18)
        self._build_head()
        self.stack = QVBoxLayout()
        self.stack.setSpacing(18)
        self.v.addLayout(self.stack)
        self.v.addStretch(1)
        self._report: CapabilityReport | None = None
        self.show_idle()

    def _build_head(self):
        row = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(5)
        col.addWidget(label("能力报告", "title"))
        self.subtitle = label("尚未开始扫描。回到「开始」拖入一个游戏。", "subtitle")
        self.subtitle.setWordWrap(True)   # 长中文路径不能把整页撑宽
        col.addWidget(self.subtitle)
        row.addLayout(col, 1)
        self.again = button("重新扫描", "refresh")
        self.again.setEnabled(False)
        self.again.clicked.connect(self.rescan.emit)
        row.addWidget(self.again, 0, Qt.AlignTop)
        self.v.addLayout(row)

    def _clear(self):
        self._headline_label = None
        while self.stack.count():
            it = self.stack.takeAt(0)
            if it.widget():
                self._drop(it.widget())
            elif it.layout():
                self._wipe(it.layout())

    def _drop(self, w):
        # 先 hide：deleteLater 的控件在事件循环处理前仍会绘制，旧内容会与新卡片重叠
        w.hide()
        w.setParent(None)
        w.deleteLater()

    def _wipe(self, layout):
        while layout.count():
            it = layout.takeAt(0)
            if it.widget():
                self._drop(it.widget())
            elif it.layout():
                self._wipe(it.layout())

    # ------------------------------------------------------------ states
    def show_idle(self):
        self._clear()
        self.subtitle.setText("尚未开始扫描。回到「开始」拖入一个游戏。")
        card = Card(padding=30)
        ic = QLabel()
        ic.setPixmap(icon("scan", palette()["primary"], 44, 1.5).pixmap(44, 44))
        ic.setAlignment(Qt.AlignCenter)
        card.body.addWidget(ic)
        t = label("等待游戏目录", "h2")
        t.setAlignment(Qt.AlignCenter)
        card.body.addWidget(t)
        card.body.addStretch(1)
        self.stack.addWidget(card)

    def show_scanning(self, target: str):
        self._clear()
        self.again.setEnabled(False)
        self.subtitle.setText(target)
        card = Card(padding=26)
        row = QHBoxLayout()
        row.setSpacing(24)
        self.ring = RingProgress()
        row.addWidget(self.ring, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(8)
        self.state_title = label("正在探测这个目录里有哪些能读、能写回的文件", "h2")
        self.state_msg = label("正在遍历游戏目录…", "muted")
        col.addWidget(self.state_title)
        col.addWidget(self.state_msg)
        col.addStretch(1)
        b = button("取消", "close")
        b.setFixedWidth(90)
        b.clicked.connect(self.cancel.emit)
        col.addWidget(b, 0, Qt.AlignLeft)
        row.addLayout(col, 1)
        card.body.addLayout(row)
        self.stack.addWidget(card)

        note = Card(soft=True, padding=14)
        note.body.addWidget(label("HG 只处理本地明文配置与存档；遇到 DRM、激活验证、联网校验与反作弊组件会主动停止。", "muted"))
        self.stack.addWidget(note)

    def set_progress(self, p: int, msg: str):
        if hasattr(self, "ring"):
            self.ring.setValue(p)
        if hasattr(self, "state_msg"):
            self.state_msg.setText(msg)

    # ------------------------------------------------------------ report
    def set_report(self, r: CapabilityReport):
        self._report = r
        self._clear()
        self.again.setEnabled(True)
        self.subtitle.setText("游戏目录：" + r.root)
        self.subtitle.setToolTip(r.root)
        c = palette()

        if r.blocked:
            card = Card(padding=22)
            row = QHBoxLayout()
            row.setSpacing(14)
            ic = QLabel()
            ic.setPixmap(icon("lock", c["coral"], 30).pixmap(30, 30))
            row.addWidget(ic, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(8)
            t = label("已按合规边界拒绝处理", "h2")
            t.setProperty("tone", "coral_text")
            col.addWidget(t)
            for line in BLOCK_MESSAGE.split("\n"):
                if line.strip():
                    l = QLabel(line.strip())
                    l.setWordWrap(True)
                    l.setProperty("tone", "soft")
                    col.addWidget(l)
            col.addSpacing(4)
            for risk in r.risks:
                if risk.blocking:
                    col.addWidget(tag(f"{risk.name} · {risk.evidence}", "coral"))
            row.addLayout(col, 1)
            card.body.addLayout(row)
            self.stack.addWidget(card)
            return

        metrics = QGridLayout()
        metrics.setSpacing(12)
        ms = [("扫描文件", f"{r.scanned_files:,}", "primary"),
              ("可解析数据文件", len(r.candidates), "green"),
              ("存档位置", len(r.save_locations), "purple"),
              ("耗时", f"{r.elapsed:.1f}s", "amber")]
        for i, (t, v, tone) in enumerate(ms):
            metrics.addWidget(MetricCard(t, v, tone), 0, i)
        self.stack.addLayout(metrics)

        # 结论卡：把「我能改什么 / 为什么别的改不了」放在最显眼的位置
        insight = Card(padding=20)
        ih = QHBoxLayout()
        ih.setSpacing(10)
        ii = QLabel()
        ii.setPixmap(icon("zap", c["primary"], 22).pixmap(22, 22))
        ih.addWidget(ii, 0, Qt.AlignTop)
        ih.addWidget(label("这个游戏里，HG 能改什么", "h2"), 1)
        rpg_info = getattr(r, "rpg", None)
        if rpg_info:
            rb = button(f"RPG 编辑 · {rpg_info.version}", "sparkle", "primary",
                        tip="金币 / 角色 / 变量 / 开关 / 背包的可视化编辑")
            rb.clicked.connect(lambda: self.goto.emit("rpg"))
            ih.addWidget(rb, 0, Qt.AlignTop)
        mb = button("内存修改", "zap", "", tip="金币 / 阳光等运行时数值：按当前值扫描进程内存")
        mb.clicked.connect(lambda: self.goto.emit("memory"))
        ih.addWidget(mb, 0, Qt.AlignTop)
        ib = button("去看推荐字段", "chevron", "primary")
        ib.clicked.connect(lambda: self.goto.emit("editor"))
        ih.addWidget(ib, 0, Qt.AlignTop)
        insight.body.addLayout(ih)
        self._headline_label = QLabel(r.headline or "正在整理结论…")
        self._headline_label.setWordWrap(True)
        self._headline_label.setProperty("tone", "soft")
        insight.body.addWidget(self._headline_label)
        if r.recommended:
            chips = QHBoxLayout()
            chips.setSpacing(6)
            chips.addWidget(label("优先看", "muted"))
            for p in r.recommended[:6]:
                chips.addWidget(tag(os.path.basename(p), "green"))
            chips.addStretch()
            insight.body.addLayout(chips)
        if r.helper_tools:
            chips2 = QHBoxLayout()
            chips2.setSpacing(6)
            chips2.addWidget(label("目录自带工具", "muted"))
            for t in r.helper_tools[:4]:
                chips2.addWidget(tag(os.path.basename(t), "purple"))
            chips2.addStretch()
            insight.body.addLayout(chips2)
        if r.why_not:
            insight.body.addWidget(hline())
            for line in r.why_not.split("\n"):
                if line.strip():
                    l = QLabel(line.strip())
                    l.setWordWrap(True)
                    l.setProperty("tone", "soft")
                    insight.body.addWidget(l)
        self.stack.addWidget(insight)

        # 引擎卡片
        eng = r.primary_engine
        card = Card(padding=20)
        head = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icon("sparkle", c["primary"], 24).pixmap(24, 24))
        head.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(3)
        col.addWidget(label(eng.name, "h2"))
        conf = "信心 " + ("高" if eng.confidence >= 0.8 else "中" if eng.confidence >= 0.5 else "低") \
            + f" · {eng.confidence * 100:.0f}%"
        col.addWidget(label(conf, "muted"))
        head.addLayout(col, 1)
        head.addStretch()
        head.addWidget(tag("明文配置可直接编辑" if eng.supported else "引擎容器不自动改写",
                           "green" if eng.supported else "amber"), 0, Qt.AlignTop)
        card.body.addLayout(head)
        card.body.addWidget(hline())
        ev = QVBoxLayout()
        ev.setSpacing(6)
        ev.addWidget(label("识别依据", "muted"))
        evidences = eng.evidence[:4]
        for i in range(0, len(evidences), 2):   # 每行 2 个，窄窗口也不会撑宽页面
            line = QHBoxLayout()
            line.setSpacing(6)
            for e in evidences[i:i + 2]:
                short = e if len(e) <= 22 else e[:21] + "…"
                chip = tag(short, "muted")
                chip.setToolTip(e)
                line.addWidget(chip)
            line.addStretch()
            ev.addLayout(line)
        card.body.addLayout(ev)
        if len(r.engines) > 1:
            others = "、".join(f"{x.name}({x.confidence * 100:.0f}%)" for x in r.engines[1:4])
            card.body.addWidget(label("其他特征：" + others, "muted"))
        self.stack.addWidget(card)

        # 风险 / 警告
        warns = [x for x in r.risks if not x.blocking]
        if warns:
            w = Card(soft=True, padding=15)
            row = QHBoxLayout()
            row.setSpacing(10)
            ic = QLabel()
            ic.setPixmap(icon("alert", c["amber"], 20).pixmap(20, 20))
            row.addWidget(ic, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(4)
            col.addWidget(label("检测到联网 / 平台组件", "h3"))
            col.addWidget(label("HG 只会改本地配置与存档，不会触碰这些组件或任何联网校验逻辑。", "muted"))
            for i in range(0, min(len(warns), 5), 2):
                chips = QHBoxLayout()
                chips.setSpacing(6)
                for x in warns[i:i + 2]:
                    t = f"{x.name} · {x.evidence}"
                    chip = tag(t if len(t) <= 30 else t[:29] + "…", "amber")
                    chip.setToolTip(t)
                    chips.addWidget(chip)
                chips.addStretch()
                col.addLayout(chips)
            row.addLayout(col, 1)
            w.body.addLayout(row)
            self.stack.addWidget(w)

        # 手工路径：已经给出针对本目录的具体结论时，不重复堆一遍通用说明
        if not r.why_not:
            manual_card = Card(padding=18)
            hr = QHBoxLayout()
            hi = QLabel()
            hi.setPixmap(icon("info", c["purple"], 20).pixmap(20, 20))
            hr.addWidget(hi)
            hr.addWidget(label("识别不了的部分，直说并给出手工路径", "h3"), 1)
            manual_card.body.addLayout(hr)
            mp = QLabel(eng.manual_path)
            mp.setWordWrap(True)
            mp.setProperty("tone", "soft")
            manual_card.body.addWidget(mp)
            if r.manual_items:
                ex = QLabel("发现的容器文件：" + "、".join(os.path.basename(x) for x in r.manual_items[:6]))
                ex.setProperty("tone", "muted_text")
                ex.setWordWrap(True)
                manual_card.body.addWidget(ex)
            self.stack.addWidget(manual_card)
        elif r.manual_items:
            insight.body.addWidget(label("发现的容器文件：" +
                                         "、".join(os.path.basename(x) for x in r.manual_items[:6]), "muted"))

        # 候选文件清单
        list_card = Card(padding=12)
        lrow = QHBoxLayout()
        lrow.addWidget(label(f"数据文件清单 · {len(r.candidates)}", "h3"), 1)
        go = button("进入数据编辑", "chevron", "primary")
        go.setEnabled(bool(r.candidates))
        go.clicked.connect(lambda: self.goto.emit("editor"))
        lrow.addWidget(go)
        list_card.body.addLayout(lrow)
        lg = QHBoxLayout()
        lg.setSpacing(8)
        lg.addWidget(label("能力分档", "muted"))
        lg.addWidget(tag("可读可写 · 自动备份回写", "green"))
        lg.addWidget(tag("只读 · 仅展示", "amber"))
        lg.addWidget(tag("手工处理 · 给出路径", "coral"))
        lg.addStretch()
        list_card.body.addLayout(lg)
        tbl = ModernTable(headers=["文件", "类型", "角色 / 建议", "大小", "位置"])
        tbl.set_column_ratios([0.23, 0.15, 0.20, 0.09, 0.33])
        tbl.setRowCount(min(len(r.candidates), 300))
        for i, p in enumerate(r.candidates[:300]):
            kind = parser_for(p) or "—"
            role, priority, noise, origin = file_role(p, r)
            cap = ("★ 优先看 · " if priority >= 65 else "") + role
            if kind == "unity":
                cap = "只读 · Unity 资源"
            try:
                size = os.path.getsize(p)
                sz = f"{size / 1024:.0f} KB" if size < 1024 ** 2 else f"{size / 1024 ** 2:.1f} MB"
            except OSError:
                sz = "—"
            inside = os.path.relpath(p, r.root)
            for j, txt in enumerate([os.path.basename(p), PARSER_LABELS.get(kind, kind), cap, sz, inside]):
                item = QTableItem(txt)
                if j == 1:
                    item.setForeground(QColor(c["primary_deep"]))
                elif j == 2:
                    tone = "green" if cap.startswith("★") else ("amber" if noise else "muted")
                    item.setForeground(QColor(c[tone]))
                elif j == 4:
                    item.setForeground(QColor(c["muted"]))
                tbl.setItem(i, j, item)
        tbl.setMinimumHeight(min(360, 60 + len(r.candidates[:300]) * 38))
        list_card.body.addWidget(tbl)
        self.stack.addWidget(list_card)

        if r.notes:
            self.stack.addWidget(label(" · ".join(r.notes), "muted"))

    def update_insight(self, report: CapabilityReport):
        """解析完成后刷新结论，不必重建整页卡片。"""
        self._report = report
        if getattr(self, "_headline_label", None) and report.headline:
            self._headline_label.setText(report.headline)

    def refresh_theme(self):
        c = palette()
        for tbl in self.findChildren(ModernTable):
            for i in range(tbl.rowCount()):
                for j, key in ((1, "primary_deep"), (4, "muted")):
                    it = tbl.item(i, j)
                    if it:
                        it.setForeground(QColor(c[key]))
                it = tbl.item(i, 2)
                if it:
                    txt = it.text()
                    tone = "green" if txt.startswith("★") else (
                        "amber" if "只读" in txt else "muted")
                    it.setForeground(QColor(c[tone]))
