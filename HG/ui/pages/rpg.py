"""RPG Maker 可视化编辑页：只有精确识别到版本才会出现编辑能力。

金币 / 角色 / 变量 / 开关 / 背包五类，带中文名、含义与建议；写入前备份，回读校验。
不支持或未识别时明确说明原因，不硬凑界面。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import backup as backup_mod
from ...core import rpgmaker as rpg
from ...core.models import CapabilityReport
from ..theme import palette
from ..widgets.common import (Card, ModernTable, NoWheelComboBox, button,
                              hline, label, muted, tag)

CATEGORIES = [("全部", "all"), ("金币", "gold"), ("角色", "actor"),
              ("装备", "equip"), ("变量", "variable"), ("开关", "switch"),
              ("背包", "item"), ("位置", "position"), ("系统", "system"),
              ("独立开关", "selfswitch")]

_ITEM_CATS = [("item", "物品"), ("weapon", "武器"), ("armor", "防具")]


class AddItemDialog(QDialog):
    """从数据库全量条目里搜索并添加物品 / 装备。"""

    def __init__(self, parent, db: "rpg.RpgDatabase", have: set, dark: bool = False):
        super().__init__(parent)
        self.setWindowTitle("添加物品 / 装备")
        self.resize(520, 560)
        self.chosen: tuple[str, int, int] | None = None
        self._db = db
        self._have = have
        self._rows: list[tuple[str, int, str]] = []

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        top = QHBoxLayout()
        self.cat = NoWheelComboBox()
        for key, label in _ITEM_CATS:
            self.cat.addItem(label, key)
        self.cat.currentIndexChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.cat)
        self.search = QLineEdit()
        self.search.setPlaceholderText("输入名称或编号搜索，例如 药、剑、101")
        self.search.textChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.search, 1)
        v.addLayout(top)

        from ..widgets.common import ModernTable
        self.table = ModernTable(headers=["编号", "名称", "状态"])
        self.table.set_column_ratios([0.18, 0.62, 0.20])
        self.table.itemSelectionChanged.connect(self._sync_ok)
        v.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        from ..widgets.common import NoWheelSpinBox, label as make_label
        bottom.addWidget(make_label("数量", "muted"))
        self.count = NoWheelSpinBox()
        self.count.setRange(1, 999999)
        self.count.setValue(1)
        bottom.addWidget(self.count)
        bottom.addStretch(1)
        self.cancel = button("取消")
        self.cancel.clicked.connect(self.reject)
        self.ok = button("加入草稿", icon_name="plus", variant="primary")
        self.ok.clicked.connect(self._accept)
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.ok)
        v.addLayout(bottom)
        self._rebuild()

    def _source(self) -> dict[int, str]:
        key = self.cat.currentData()
        return {"item": self._db.items, "weapon": self._db.weapons,
                "armor": self._db.armors}.get(key, {})

    def _rebuild(self):
        q = (self.search.text() or "").strip().lower()
        category = self.cat.currentData()
        self._rows = []
        for item_id, name in sorted(self._source().items()):
            if q and q not in str(item_id) and q not in name.lower():
                continue
            self._rows.append((category, item_id, name))
        c = palette()
        self.table.setRowCount(len(self._rows))
        for i, (_, item_id, name) in enumerate(self._rows):
            status = "背包已有" if (category, item_id) in self._have else "可添加"
            for j, txt in enumerate((str(item_id), name, status)):
                it = QTableWidgetItem(txt)
                it.setToolTip(txt)
                it.setForeground(QColor(c["primary_deep"] if j == 1 else
                                        c["muted"] if j == 2 else c["text"]))
                self.table.setItem(i, j, it)
        self._sync_ok()

    def _sync_ok(self):
        self.ok.setEnabled(bool(self.table.selectedIndexes()))

    def _accept(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        category, item_id, _ = self._rows[rows[0].row()]
        self.chosen = (category, item_id, self.count.value())
        self.accept()


class RpgPage(QWidget):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.report: CapabilityReport | None = None
        self.info = None
        self.db: rpg.RpgDatabase | None = None
        self.save: rpg.RpgSave | None = None
        self.drafts: dict[str, str] = {}
        self.rows: list[rpg.RpgField] = []
        self._filling = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setObjectName("PageScroll")
        outer.addWidget(scroll)
        content = QWidget()
        content.setObjectName("PageContent")
        scroll.setWidget(content)
        v = QVBoxLayout(content)
        v.setContentsMargins(30, 24, 30, 22)
        v.setSpacing(14)

        head = QHBoxLayout()
        hc = QVBoxLayout()
        hc.setSpacing(3)
        hc.addWidget(label("RPG 编辑", "title"))
        hc.addWidget(label("可视化编辑金币、等级、变量、开关与背包，写入前自动备份并回读校验", "subtitle"))
        head.addLayout(hc, 1)
        self.conf_tag = tag("未识别", "muted")
        head.addWidget(self.conf_tag, 0, Qt.AlignTop)
        v.addLayout(head)

        # 引擎识别卡：把证据摆在用户面前
        self.engine_card = Card(padding=16)
        self.engine_card.body.addWidget(label("① 引擎识别", "h2"))
        self.engine_card.body.addWidget(hline())
        self.engine_text = muted("先拖入一个游戏目录，HG 会先做引擎与版本识别。")
        self.engine_text.setWordWrap(True)
        self.engine_card.body.addWidget(self.engine_text)
        self.evidence = QLabel("")
        self.evidence.setWordWrap(True)
        self.evidence.setProperty("tone", "muted_tiny")
        self.engine_card.body.addWidget(self.evidence)
        v.addWidget(self.engine_card)

        # 编辑器卡
        self.edit_card = Card(padding=16)
        er = self.edit_card.row(9)
        er.addWidget(label("② 选择存档", "h2"), 1)
        self.refresh_btn = button("重新查找", "refresh")
        self.refresh_btn.clicked.connect(lambda: self.set_report(self.report) if self.report else None)
        er.addWidget(self.refresh_btn)
        self.save_box = NoWheelComboBox()
        self.save_box.setMinimumWidth(280)
        self.save_box.currentIndexChanged.connect(lambda _: self._load_current())
        er.addWidget(self.save_box, 2)
        self.edit_card.body.addWidget(hline())

        fr = self.edit_card.row(9)
        self.cat_box = NoWheelComboBox()
        for text, key in CATEGORIES:
            self.cat_box.addItem(text, key)
        self.cat_box.currentIndexChanged.connect(lambda _: self._fill_fields())
        fr.addWidget(self.cat_box)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索名称 / 编号，例如 所持金、金币、变量 3、勇者")
        self.search.textChanged.connect(lambda _: self._fill_fields())
        fr.addWidget(self.search, 1)
        # 常用快捷搜索：游戏把钱存在命名变量里时，一键就能筛出来
        quick = button("找金币", "zap", tip="按名称筛选金币 / 金钱 / 所持金相关字段")
        quick.clicked.connect(lambda: self._quick_search("金币 金钱 所持"))
        fr.addWidget(quick)
        self.recommended = QCheckBox("只看推荐")
        self.recommended.setChecked(True)
        self.recommended.stateChanged.connect(lambda _: self._fill_fields())
        fr.addWidget(self.recommended)
        self.add_item_btn = button("添加物品 / 装备", "plus")
        self.add_item_btn.clicked.connect(lambda: self._add_item())
        fr.addWidget(self.add_item_btn)
        self.edit_card.body.addLayout(fr)

        self.table = ModernTable(headers=["名称", "分类", "当前值", "新值（可编辑）", "说明"])
        self.table.set_column_ratios([0.28, 0.12, 0.13, 0.19, 0.28])
        self.table.setMinimumHeight(260)
        self.table.itemChanged.connect(self._on_cell_changed)
        self.edit_card.body.addWidget(self.table)

        ar = self.edit_card.row(9)
        self.status = muted("双击「新值」列直接填写，最后点「应用到存档」；写入前自动备份。")
        self.status.setWordWrap(True)
        ar.addWidget(self.status, 1)
        self.draft_tag = tag("草稿 0", "muted")
        ar.addWidget(self.draft_tag)
        self.apply_btn = button("应用到存档", "check", "primary")
        self.apply_btn.clicked.connect(lambda: self._apply())
        ar.addWidget(self.apply_btn)
        v.addWidget(self.edit_card)
        v.addStretch(1)

        self.edit_card.hide()

    # ---------------------------------------------------------------- report
    def set_report(self, report: CapabilityReport | None):
        self.report = report
        self.info = getattr(report, "rpg", None) if report else None
        self.save = None
        self.db = None
        self.drafts.clear()
        if not self.info:
            self.conf_tag.setText("未识别")
            self.conf_tag.setProperty("tone", "muted")
            primary = report.primary_engine.name if report else "未扫描"
            self.engine_text.setText(
                f"识别结果是「{primary}」，不是可精确识别的 RPG Maker 版本；"
                "因此这里不会出现猜测性的编辑项。若你确认是 RPG Maker 游戏，"
                "请检查目录里是否有 data/System.json、www/js/rpg_managers.js，"
                "或 Data/System.rvdata2 与 RGSS*.dll。")
            self.evidence.setText("")
            self.edit_card.hide()
            return

        self.conf_tag.setText(f"{self.info.version} · {self.info.confidence:.0%}")
        self.conf_tag.setProperty("tone", "green")
        self.engine_text.setText(
            f"已精确识别：RPG Maker {self.info.version}。{self.info.note}"
            " 只有多信号交叉验证通过才会启用编辑。")
        self.evidence.setText("证据：" + " · ".join(self.info.evidence[:6]))
        self.db = rpg.load_database(report.root, self.info)
        saves = rpg.find_saves(report.root, self.info)
        self.save_box.blockSignals(True)
        self.save_box.clear()
        for p in saves:
            self.save_box.addItem(os.path.relpath(p, report.root), p)
        self.save_box.blockSignals(False)
        self.edit_card.show()
        if saves:
            self._load_current()
        else:
            self.status.setText("没有找到可编辑存档。先在游戏里存一次档，再点「重新查找」。")
            self.table.setRowCount(0)

    def _load_current(self):
        if not self.info or not self.save_box.count():
            return
        path = self.save_box.currentData()
        try:
            self.save = rpg.load_save(path, self.info, self.db or rpg.RpgDatabase())
        except Exception as e:
            self.save = None
            self.table.setRowCount(0)
            self.status.setText(f"存档读取失败：{e}")
            return
        self.drafts.clear()
        self._sync_draft_tag()
        self._fill_fields()
        self.status.setText(f"已读取 {os.path.basename(path)} · {len(self.save.fields)} 个可编辑项；"
                            "「新值」列可改，写入前自动备份并回读校验。")

    # ---------------------------------------------------------------- table
    def _visible(self) -> list[rpg.RpgField]:
        if not self.save:
            return []
        cat = self.cat_box.currentData()
        q = (self.search.text() or "").strip().lower()
        out = []
        for f in self.save.fields:
            if cat != "all" and f.category != cat:
                continue
            if self.recommended.isChecked() and f.tier != "recommended":
                continue
            terms = getattr(self, "_quick_terms", [])
            if terms:
                hay = f.name.lower()
                if not any(t in hay for t in terms):
                    continue
            elif q and q not in f.name.lower() and q not in f.key.lower():
                continue
            out.append(f)
        return out

    def _fill_fields(self):
        if not self.save:
            return
        self._filling = True
        self.rows = self._visible()
        self.table.setRowCount(len(self.rows))
        c = palette()
        for i, f in enumerate(self.rows):
            cells = [f.name, f.category, rpg_display(f.value),
                     self.drafts.get(f.key, rpg_display(f.value)),
                     f.meaning + (" · " + f.advice if f.advice else "")]
            for j, txt in enumerate(cells):
                it = QTableWidgetItem(str(txt))
                it.setToolTip(str(txt))
                if j == 3:
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                    it.setData(Qt.UserRole, f.key)
                elif j == 0:
                    it.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(c["primary_deep"]))
                else:
                    it.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(
                        c["green"] if j == 2 else c["muted"]))
                self.table.setItem(i, j, it)
        self._filling = False
        if not self.rows:
            self.status.setText("没有匹配项。取消「只看推荐」或换个分类 / 关键词试试。")

    def _quick_search(self, words: str):
        """一键筛选常用关键词（空格分隔，命中任一即显示）。"""
        self.cat_box.setCurrentIndex(0)
        self.recommended.setChecked(False)
        self.search.setText("")
        self._quick_terms = [w for w in words.split() if w]
        self._fill_fields()
        self._quick_terms = []

    def _on_cell_changed(self, item):
        if self._filling or item.column() != 3:
            return
        key = item.data(Qt.UserRole)
        if key:
            self.drafts[key] = item.text()
            self._sync_draft_tag()

    def _sync_draft_tag(self):
        n = len(self.drafts)
        self.draft_tag.setText(f"草稿 {n}")
        self.draft_tag.setProperty("tone", "amber" if n else "muted")
        self.draft_tag.style().polish(self.draft_tag)

    # ---------------------------------------------------------------- add/apply
    def _add_item(self):
        if not self.save or not self.db:
            QMessageBox.information(self, "无法添加", "请先读取一个存档")
            return
        dlg = AddItemDialog(self, self.db, self._all_items_in_save(), self.cfg.get("dark", False))
        if dlg.exec() != QDialog.Accepted or dlg.chosen is None:
            return
        category, item_id, count = dlg.chosen
        fkey = rpg.add_item_field(self.save, category, item_id, self.db)
        if not fkey:
            QMessageBox.warning(self, "添加失败", "没能把这个条目加入草稿")
            return
        self.drafts[fkey] = str(count)
        self.recommended.setChecked(False)
        self.cat_box.setCurrentIndex(0)
        self._fill_fields()
        label = (self.db.items if category == "item" else
                 self.db.weapons if category == "weapon" else self.db.armors).get(item_id, item_id)
        self.status.setText(f"已加入草稿：{label} × {count}，点「应用到存档」生效")

    def _all_items_in_save(self) -> set[tuple[str, int]]:
        """背包里已有的条目，对话框里标注「已有」，避免重复添加。"""
        have: set[tuple[str, int]] = set()
        for f in self.save.fields if self.save else []:
            if f.category in ("item", "weapon", "armor"):
                try:
                    have.add((f.category, int(f.key.rsplit(":", 1)[-1])))
                except ValueError:
                    pass
        return have

    def _apply(self):
        if not self.save or not self.drafts:
            QMessageBox.information(self, "没有改动", "请先在「新值」列填写要改的数值")
            return
        bad = []
        for f in self.save.fields:
            if f.key not in self.drafts:
                continue
            raw = self.drafts[f.key].strip()
            try:
                if f.kind == "bool":
                    if raw.lower() not in ("true", "false", "1", "0", "是", "否"):
                        raise ValueError("开关请填 true / false")
                else:
                    float(raw.replace(",", ""))
            except ValueError:
                bad.append(f"{f.name}: {raw}")
        if bad:
            QMessageBox.warning(self, "数值不合法", "请检查：\n" + "\n".join(bad[:8]))
            return
        bdir = self.cfg.get("backup_dir", "")
        entry = backup_mod.create_backup([self.save.path], self.report.root if self.report else "",
                                         "RPG 编辑写入前", bdir)
        if not entry:
            QMessageBox.warning(self, "备份失败", "写入前没能创建备份，已取消写入")
            return
        ok, msg = rpg.apply_edits(self.save, dict(self.drafts))
        if ok:
            self.drafts.clear()
            self._sync_draft_tag()
            self._fill_fields()
        self.status.setText(msg + ("；已创建备份，可在「备份还原」页恢复。" if ok else "；原文件未改动。"))
        (QMessageBox.information if ok else QMessageBox.warning)(self, "应用结果", msg)

    def refresh_theme(self):
        self.conf_tag.style().polish(self.conf_tag)


def rpg_display(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)
