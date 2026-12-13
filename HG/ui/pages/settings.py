"""设置与关于页。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLineEdit,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget,
                               QLabel)

from ...core.safety import DISCLAIMER
from ...version import APP_VERSION
from ..theme import palette
from ..widgets.common import Card, button, hline, icon, label, tag

VERSION = APP_VERSION


class SettingsPage(QWidget):
    theme_changed = Signal(bool)
    changed = Signal()
    check_update_requested = Signal()

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(scroll)
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        scroll.setWidget(content)
        v = QVBoxLayout(content)
        v.setContentsMargins(34, 28, 34, 30)
        v.setSpacing(16)
        c = palette()

        head = QHBoxLayout()
        hc = QVBoxLayout()
        hc.setSpacing(4)
        hc.addWidget(label("设置与关于", "title"))
        hc.addWidget(label(f"HG v{VERSION} · 本地运行，不上传数据；检测更新时访问 GitHub", "subtitle"))
        head.addLayout(hc, 1)
        head.addWidget(tag("仅供学习使用", "purple"), 0, Qt.AlignTop)
        v.addLayout(head)

        # 外观
        card = Card(padding=18)
        card.body.addWidget(label("外观", "h2"))
        card.body.addWidget(hline())
        row = card.row(12)
        self.dark = QCheckBox("深色模式")
        self.dark.setChecked(bool(cfg.get("dark", False)))
        self.dark.stateChanged.connect(lambda s: self.theme_changed.emit(bool(s)))
        row.addWidget(self.dark)
        row.addStretch(1)
        row.addWidget(label("配色取自 HG 图标的蓝 / 绿 / 紫马卡龙渐变", "muted"))
        v.addWidget(card)

        # 更新
        upd = Card(padding=18)
        upd.body.addWidget(label("更新", "h2"))
        upd.body.addWidget(hline())
        self.auto_update = QCheckBox("启动时自动检测更新（仅访问 GitHub 发布页）")
        self.auto_update.setChecked(bool(cfg.get("auto_check_update", True)))
        self.auto_update.stateChanged.connect(self._save)
        upd.body.addWidget(self.auto_update)
        ur = upd.row(10)
        self.check_update_btn = button("检查更新", "refresh")
        self.check_update_btn.clicked.connect(self.check_update_requested.emit)
        ur.addWidget(self.check_update_btn)
        ur.addWidget(label(f"当前版本 v{VERSION}", "muted"))
        ur.addStretch(1)
        upd.body.addWidget(label("发现新版本可直接下载一键安装包；不想升级可随时点「稍后」。", "muted"))
        v.addWidget(upd)

        # 扫描
        card2 = Card(padding=18)
        card2.body.addWidget(label("扫描", "h2"))
        card2.body.addWidget(hline())
        self.probe_saves = QCheckBox("同时探测本机常见存档位置")
        self.probe_saves.setToolTip("LocalAppData / Documents / Saved Games / Steam userdata 等位置")
        self.probe_saves.setChecked(bool(cfg.get("scan_save_locations", True)))
        self.probe_saves.stateChanged.connect(self._save)
        card2.body.addWidget(self.probe_saves)
        r2 = card2.row(10)
        r2.addWidget(label("最多解析的候选文件数", "h3"))
        self.maxcand = QSpinBox()
        self.maxcand.setRange(20, 1000)
        self.maxcand.setSingleStep(20)
        self.maxcand.setValue(int(cfg.get("max_candidates", 240)))
        self.maxcand.valueChanged.connect(self._save)
        r2.addWidget(self.maxcand)
        r2.addStretch(1)
        card2.body.addWidget(label("数值越大覆盖越广，但扫描与解析会更慢。", "muted"))
        v.addWidget(card2)

        # 备份
        card3 = Card(padding=18)
        card3.body.addWidget(label("备份", "h2"))
        card3.body.addWidget(hline())
        r3 = card3.row(10)
        self.bdir = QLineEdit(cfg.get("backup_dir", ""))
        self.bdir.setReadOnly(True)
        r3.addWidget(self.bdir, 1)
        b = button("更改", "folder")
        b.clicked.connect(self._choose_dir)
        r3.addWidget(b)
        card3.body.addWidget(label("所有写入前都会先在此创建快照；失败时自动还原。", "muted"))
        v.addWidget(card3)

        # 规则库
        card4 = Card(padding=18)
        card4.body.addWidget(label("语义规则库", "h2"))
        card4.body.addWidget(hline())
        recipe_tip = label(
            "HG 用字段命名启发式识别「货币 / 生命 / 经验 / 掉落率」等类别。"
            "想为具体游戏补充规则，可在 recipes 目录放一个 JSON："
            " {\"player.gold\": \"currency\", \"SaveData.HP\": {\"category\": \"health\", \"readonly\": false}}",
            "muted")
        recipe_tip.setWordWrap(True)
        card4.body.addWidget(recipe_tip)
        r4 = card4.row(10)
        ob = button("打开规则目录", "folder")
        ob.clicked.connect(self._open_recipes)
        r4.addWidget(ob)
        r4.addStretch(1)
        v.addWidget(card4)

        # 合规边界
        card5 = Card(padding=18)
        card5.body.addWidget(label("合规边界", "h2"))
        card5.body.addWidget(hline())
        lines = [
            "仅本地、个人使用；面向已买断、可离线运行的单机游戏。",
            "不碰 DRM、激活验证、联网校验、反作弊；检测到即主动拒绝。",
            "内存扫描只读写本地进程数值，不注入代码、不改 exe 文件。",
            "读取覆盖不等于回写覆盖；不支持的结构会明确给出手工路径。",
        ]
        for t in lines:
            r = QHBoxLayout()
            ic = QLabel()
            ic.setPixmap(icon("shield", c["green"], 16).pixmap(16, 16))
            r.addWidget(ic)
            l = QLabel(t)
            l.setWordWrap(True)
            l.setProperty("tone", "soft")
            r.addWidget(l, 1)
            card5.body.addLayout(r)
        v.addWidget(card5)

        # 免责声明
        card6 = Card(padding=20)
        hr = QHBoxLayout()
        hr.addWidget(label("免责声明", "h2"), 1)
        hr.addWidget(tag("使用前请阅读", "amber"))
        card6.body.addLayout(hr)
        card6.body.addWidget(hline())
        disc = QLabel(DISCLAIMER)
        disc.setWordWrap(True)
        disc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        disc.setProperty("tone", "card_text")
        card6.body.addWidget(disc)
        v.addWidget(card6)

        foot = label("HG · 护肝，慢慢玩 · 本项目仅用于学习与技术交流")
        foot.setProperty("role", "muted")
        foot.setAlignment(Qt.AlignCenter)
        v.addWidget(foot)
        v.addStretch(1)

    def _save(self, *_):
        self.cfg["dark"] = self.dark.isChecked()
        self.cfg["auto_check_update"] = self.auto_update.isChecked()
        self.cfg["scan_save_locations"] = self.probe_saves.isChecked()
        self.cfg["max_candidates"] = self.maxcand.value()
        from ...core.config import save
        save(self.cfg)
        self.changed.emit()

    def _choose_dir(self):
        p = QFileDialog.getExistingDirectory(self, "选择备份目录", self.bdir.text())
        if p:
            self.cfg["backup_dir"] = p
            self.bdir.setText(p)
            from ...core.config import save
            save(self.cfg)
            self.changed.emit()

    def _open_recipes(self):
        d = self.cfg.get("recipes_dir", "")
        os.makedirs(d, exist_ok=True)
        os.startfile(d)
