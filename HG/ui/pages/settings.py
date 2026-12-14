"""设置与关于页：左侧分类导航 + 右侧分区内容，每个设置项都有悬停说明。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from ...core.safety import DISCLAIMER
from ...version import APP_VERSION
from ..theme import palette
from ..widgets.common import Card, NoWheelSpinBox, button, hline, icon, label, tag

VERSION = APP_VERSION

# 导航项：(标题, 图标名, 主题色键, 简短说明)
_SECTIONS = (
    ("外观与更新", "settings", "primary", "主题、版本与更新检测"),
    ("进程与扫描", "search", "purple", "进程列表与内存/文件扫描偏好"),
    ("文件与规则", "folder", "green", "备份位置与语义规则库"),
    ("合规与关于", "shield", "amber", "使用边界与免责声明"),
)


def _section_icon(name: str, color_key: str, size: int = 18):
    return icon(name, palette()[color_key], size, 1.8)


class SettingsPage(QWidget):
    theme_changed = Signal(bool)
    changed = Signal()
    check_update_requested = Signal()

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        head = QHBoxLayout()
        head.setContentsMargins(34, 26, 34, 12)
        hc = QVBoxLayout()
        hc.setSpacing(4)
        hc.addWidget(label("设置与关于", "title"))
        hc.addWidget(label(f"HG v{VERSION} · 本地运行，不上传数据；检测更新时访问 GitHub", "subtitle"))
        head.addLayout(hc, 1)
        head.addWidget(tag("仅供学习使用", "purple"), 0, Qt.AlignTop)
        outer.addLayout(head)

        body = QHBoxLayout()
        body.setContentsMargins(34, 4, 34, 28)
        body.setSpacing(18)

        # ---------------- 左侧分类导航 ----------------
        self.nav = QListWidget()
        self.nav.setObjectName("SettingsNav")
        self.nav.setFixedWidth(190)
        self.nav.setSpacing(4)
        self.nav.setToolTip("按类别浏览设置；切换主题后图标颜色会自动更新")
        self.nav.currentRowChanged.connect(self._on_nav)
        body.addWidget(self.nav)

        # ---------------- 右侧内容栈 ----------------
        self.stack = QStackedWidget()
        self.stack.setObjectName("SettingsStack")
        for title, ico_name, color_key, desc in _SECTIONS:
            it = QListWidgetItem(_section_icon(ico_name, color_key), f"  {title}")
            it.setToolTip(desc)
            it.setSizeHint(QSize(178, 44))
            self.nav.addItem(it)
            panel = self._make_panel(title, desc)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)
            scroll.setViewportMargins(0, 0, 8, 0)
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(14)
            panel(hl)
            hl.addStretch(1)
            scroll.setWidget(holder)
            self.stack.addWidget(scroll)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)

        self.nav.setCurrentRow(0)

    # ------------------------------------------------------------ navigation
    def _on_nav(self, row: int):
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)

    def refresh_theme(self):
        """主题切换后刷新导航图标颜色（复用主窗口的统一调用）。"""
        for i, (_, ico_name, color_key, _) in enumerate(_SECTIONS):
            item = self.nav.item(i)
            if item is not None:
                item.setIcon(_section_icon(ico_name, color_key))

    # ------------------------------------------------------------ panels
    def _panel_head(self, lay: QVBoxLayout, title: str, desc: str):
        lay.addWidget(label(title, "h2"))
        lay.addWidget(label(desc, "muted"))
        lay.addWidget(hline())

    def _make_panel(self, key: str, desc: str):
        """返回一个往 QVBoxLayout 里填充该分类控件的函数。"""
        builders = {
            "外观与更新": self._panel_appearance,
            "进程与扫描": self._panel_scan,
            "文件与规则": self._panel_files,
            "合规与关于": self._panel_about,
        }
        return lambda lay: builders[key](lay)

    def _panel_appearance(self, lay: QVBoxLayout):
        self._panel_head(lay, "外观", "让界面更符合你的使用习惯")

        card = Card(padding=18)
        card.body.addWidget(label("主题", "h3"))
        row = card.row(12)
        self.dark = QCheckBox("深色模式")
        self.dark.setChecked(bool(self.cfg.get("dark", False)))
        self.dark.setToolTip("浅色 / 深色两套配色，切换时不会重建界面，已打开的窗口会即时更新")
        self.dark.stateChanged.connect(lambda s: self.theme_changed.emit(bool(s)))
        row.addWidget(self.dark)
        row.addStretch(1)
        row.addWidget(label("配色取自 HG 图标的蓝 / 绿 / 紫马卡龙渐变", "muted"))
        card.body.addWidget(label("字体与圆角随主题统一调整，无需重启。", "muted"))
        lay.addWidget(card)

        upd = Card(padding=18)
        upd.body.addWidget(label("更新", "h3"))
        self.auto_update = QCheckBox("启动时自动检测更新（仅访问 GitHub 发布页）")
        self.auto_update.setChecked(bool(self.cfg.get("auto_check_update", True)))
        self.auto_update.setToolTip("开启后每次启动只读取 GitHub 的最新发布信息，不会下载或上传任何本地数据")
        self.auto_update.stateChanged.connect(self._save)
        upd.body.addWidget(self.auto_update)
        ur = upd.row(10)
        self.check_update_btn = button("检查更新", "refresh")
        self.check_update_btn.setToolTip("立即查看是否有新版本；只访问 GitHub 官方发布页")
        self.check_update_btn.clicked.connect(self.check_update_requested.emit)
        ur.addWidget(self.check_update_btn)
        ur.addWidget(label(f"当前版本 v{VERSION}", "muted"))
        ur.addStretch(1)
        upd.body.addWidget(label("发现新版本可直接下载一键安装包；不想升级可随时点「稍后」。", "muted"))
        lay.addWidget(upd)

    def _panel_scan(self, lay: QVBoxLayout):
        self._panel_head(lay, "进程与扫描", "控制进程列表的显示方式与扫描开销")

        proc_card = Card(padding=18)
        proc_card.body.addWidget(label("进程列表", "h3"))
        self.show_all = QCheckBox("显示全部程序（关闭时隐藏系统进程与常见非游戏软件）")
        self.show_all.setChecked(bool(self.cfg.get("show_all_processes", False)))
        self.show_all.setToolTip(
            "默认只显示可能是游戏的进程（隐藏系统服务、浏览器、办公与开发工具）。"
            "游戏没出现在列表里时再打开本项，或在进程窗口里临时勾选「显示全部程序」。")
        self.show_all.stateChanged.connect(self._save)
        proc_card.body.addWidget(self.show_all)
        proc_card.body.addWidget(label(
            "关闭时能更快找到游戏本体；无论怎么设置，都可以在进程窗口里手动输入 PID。", "muted"))
        lay.addWidget(proc_card)

        scan_card = Card(padding=18)
        scan_card.body.addWidget(label("文件扫描", "h3"))
        self.probe_saves = QCheckBox("同时探测本机常见存档位置")
        self.probe_saves.setToolTip("LocalAppData / Documents / Saved Games / Steam userdata 等位置")
        self.probe_saves.setChecked(bool(self.cfg.get("scan_save_locations", True)))
        self.probe_saves.stateChanged.connect(self._save)
        scan_card.body.addWidget(self.probe_saves)
        r2 = scan_card.row(10)
        r2.addWidget(label("最多解析的候选文件数", "h3"))
        self.maxcand = NoWheelSpinBox()
        self.maxcand.setRange(20, 1000)
        self.maxcand.setSingleStep(20)
        self.maxcand.setValue(int(self.cfg.get("max_candidates", 240)))
        self.maxcand.setToolTip("数值越大覆盖越广，但扫描与解析会更慢；鼠标滚轮不会误改这个值")
        self.maxcand.valueChanged.connect(self._save)
        r2.addWidget(self.maxcand)
        r2.addStretch(1)
        scan_card.body.addWidget(label("数值越大覆盖越广，但扫描与解析会更慢。", "muted"))
        lay.addWidget(scan_card)

    def _panel_files(self, lay: QVBoxLayout):
        self._panel_head(lay, "备份与规则", "写入快照位置与字段语义规则")

        card3 = Card(padding=18)
        card3.body.addWidget(label("备份目录", "h3"))
        r3 = card3.row(10)
        self.bdir = QLineEdit(self.cfg.get("backup_dir", ""))
        self.bdir.setReadOnly(True)
        self.bdir.setToolTip("所有写入前都会先在此创建快照；失败时自动还原。想换位置点右侧「更改」")
        r3.addWidget(self.bdir, 1)
        b = button("更改", "folder")
        b.setToolTip("选择一个有写入权限的文件夹存放备份快照")
        b.clicked.connect(self._choose_dir)
        r3.addWidget(b)
        card3.body.addWidget(label("所有写入前都会先在此创建快照；失败时自动还原。", "muted"))
        lay.addWidget(card3)

        card4 = Card(padding=18)
        card4.body.addWidget(label("语义规则库", "h3"))
        recipe_tip = label(
            "HG 用字段命名启发式识别「货币 / 生命 / 经验 / 掉落率」等类别。"
            "想为具体游戏补充规则，可在 recipes 目录放一个 JSON："
            " {\"player.gold\": \"currency\", \"SaveData.HP\": {\"category\": \"health\", \"readonly\": false}}",
            "muted")
        recipe_tip.setWordWrap(True)
        recipe_tip.setToolTip("规则文件是本地 JSON，只对字段识别与显示名起作用，不改动游戏文件结构")
        card4.body.addWidget(recipe_tip)
        r4 = card4.row(10)
        ob = button("打开规则目录", "folder")
        ob.setToolTip("在本机文件管理器中打开规则目录，放入或编辑 JSON 规则后重新扫描即可生效")
        ob.clicked.connect(self._open_recipes)
        r4.addWidget(ob)
        r4.addStretch(1)
        lay.addWidget(card4)

    def _panel_about(self, lay: QVBoxLayout):
        self._panel_head(lay, "合规边界", "HG 能做什么、不能做什么")

        card5 = Card(padding=18)
        lines = [
            "仅本地、个人使用；面向已买断、可离线运行的单机游戏。",
            "不碰 DRM、激活验证、联网校验、反作弊；检测到即主动拒绝。",
            "内存扫描只读写本地进程数值，不注入代码、不改 exe 文件。",
            "读取覆盖不等于回写覆盖；不支持的结构会明确给出手工路径。",
        ]
        c = palette()
        for t in lines:
            r = QHBoxLayout()
            ic = QLabel()
            ic.setPixmap(icon("shield", c["green"], 16).pixmap(16, 16))
            ic.setToolTip("HG 的本地使用边界")
            r.addWidget(ic)
            l = QLabel(t)
            l.setWordWrap(True)
            l.setProperty("tone", "soft")
            l.setToolTip(t)
            r.addWidget(l, 1)
            card5.body.addLayout(r)
        lay.addWidget(card5)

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
        disc.setToolTip("使用 HG 前请完整阅读本声明")
        card6.body.addWidget(disc)
        lay.addWidget(card6)

        foot = label("HG · 护肝，慢慢玩 · 本项目仅用于学习与技术交流")
        foot.setProperty("role", "muted")
        foot.setAlignment(Qt.AlignCenter)
        lay.addWidget(foot)

    # ------------------------------------------------------------ handlers
    def _save(self, *_):
        self.cfg["dark"] = self.dark.isChecked()
        self.cfg["auto_check_update"] = self.auto_update.isChecked()
        self.cfg["scan_save_locations"] = self.probe_saves.isChecked()
        self.cfg["max_candidates"] = self.maxcand.value()
        self.cfg["show_all_processes"] = self.show_all.isChecked()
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
