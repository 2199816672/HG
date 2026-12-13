"""数据编辑页：字段浏览、筛选、批量护肝操作、新增条目与一键应用。"""
from __future__ import annotations

import os
from collections import defaultdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSplitter,
                               QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget, QAbstractItemView)

from ...core.models import Edit, Field, FieldKind, ParsedFile, coerce_value
from ...core.recipes import CATEGORIES, label_of
from ...core.writers import apply_edits
from ..theme import palette
from ..widgets.common import (Card, ModernTable, NoWheelComboBox, button,
                              hline, icon, label, tag)

MAX_ROWS = 6000


class AddEntryDialog(QDialog):
    def __init__(self, parsed: list[ParsedFile], parent=None):
        super().__init__(parent)
        self.setWindowTitle("新增条目")
        self.setMinimumWidth(420)
        c = palette()
        self.setStyleSheet(f"QDialog {{ background: {c['root']}; }} QLabel {{ color: {c['text']}; }}")
        f = QFormLayout(self)
        f.setContentsMargins(22, 22, 22, 18)
        f.setSpacing(12)
        self.file = NoWheelComboBox()
        for p in parsed:
            if p.ok and p.parser not in ("unity",):
                self.file.addItem(os.path.basename(p.path), p.path)
        self.key = QLineEdit()
        self.key.setPlaceholderText("例如 new_currency 或 新增字段")
        self.value = QLineEdit("100")
        self.kind = NoWheelComboBox()
        self.kind.addItems(["整数", "小数", "文本", "布尔"])
        f.addRow("目标文件", self.file)
        f.addRow("键 / 字段名", self.key)
        f.addRow("值", self.value)
        f.addRow("类型", self.kind)
        note = QLabel("仅对 JSON / YAML / INI / TOML / 键值文本 / CSV / SQLite 支持追加；"
                      "写入前会自动备份。")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {c['muted']}; font-size: 12px;")
        f.addRow(note)
        row = QHBoxLayout()
        row.addStretch()
        cancel = button("取消")
        ok = button("添加", "plus", "primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        f.addRow(row)

    def result_data(self):
        kinds = [FieldKind.INT, FieldKind.FLOAT, FieldKind.STR, FieldKind.BOOL]
        k = kinds[self.kind.currentIndex()]
        try:
            v = coerce_value(self.value.text(), k)
        except ValueError as e:
            QMessageBox.warning(self, "值不合法", str(e))
            return None
        return self.file.currentData(), self.key.text().strip(), v, k


class EditorPage(QWidget):
    applied = Signal(object)
    goto = Signal(str)
    reparse = Signal()

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.parsed: list[ParsedFile] = []
        self.fields: list[Field] = []
        self.drafts: dict[str, object] = {}
        self.report = None
        self.rows: list[Field] = []
        self.by_path: dict[str, ParsedFile] = {}
        self._loading = False
        self._build()

    # ------------------------------------------------------------ UI
    def _build(self):
        c = palette()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(34, 22, 34, 18)
        outer.setSpacing(11)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(label("数据编辑", "title"))
        self.sub = label("先扫描一个游戏目录，HG 会把能改的字段列在这里。", "subtitle")
        col.addWidget(self.sub)
        head.addLayout(col, 1)
        self.apply_btn = button("应用修改", "zap", "primary")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self.apply_changes)
        head.addWidget(self.apply_btn, 0, Qt.AlignTop)
        outer.addLayout(head)

        # 「我能改什么」引导条：把探测结论放在第一屏，避免用户面对几千行发懵
        self.guide = Card(padding=11, soft=True)
        grow = QHBoxLayout()
        grow.setSpacing(12)
        gi = QLabel()
        gi.setPixmap(icon("info", palette()["primary"], 20).pixmap(20, 20))
        grow.addWidget(gi, 0, Qt.AlignTop)
        self.guide_text = QLabel("先扫描一个游戏目录，HG 会告诉你哪些字段值得改。")
        self.guide_text.setWordWrap(True)
        self.guide_text.setProperty("tone", "soft")
        grow.addWidget(self.guide_text, 1)
        gbtn = button("看能力报告", "chevron")
        gbtn.clicked.connect(lambda: self.goto.emit("scan"))
        grow.addWidget(gbtn, 0, Qt.AlignTop)
        self.guide.body.addLayout(grow)
        outer.addWidget(self.guide)

        tools = Card(padding=12)
        r = tools.row(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索字段名 / 路径 / 文件…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(140)
        self.search.textChanged.connect(self.refresh_table)
        r.addWidget(self.search, 2)
        self.scope = NoWheelComboBox()
        self.scope.addItem("推荐优先", "recommended")
        self.scope.addItem("全部可改字段", "editable")
        self.scope.addItem("全部字段（含资源清单）", "all")
        self.scope.addItem("仅不建议改 / 只读", "noise")
        self.scope.setToolTip("默认只显示值得优先看的字段，避免被几千条资源路径淹没")
        self.scope.setMinimumWidth(100)
        self.scope.setMaximumWidth(150)
        self.scope.currentIndexChanged.connect(self.refresh_table)
        r.addWidget(self.scope, 1)
        self.cat = NoWheelComboBox()
        self.cat.addItem("全部类别", "")
        for k, v in CATEGORIES.items():
            self.cat.addItem(v["label"], k)
        self.cat.setMinimumWidth(100)
        self.cat.setMaximumWidth(140)
        self.cat.currentIndexChanged.connect(self.refresh_table)
        r.addWidget(self.cat, 1)
        self.only_num = QCheckBox("只看数值")
        self.only_num.stateChanged.connect(self.refresh_table)
        r.addWidget(self.only_num)
        self.only_edit = QCheckBox("只看待改")
        self.only_edit.stateChanged.connect(self.refresh_table)
        r.addWidget(self.only_edit)
        r.addStretch(1)
        outer.addWidget(tools)

        ops = Card(padding=10)
        r2 = ops.row(9)
        r2.addWidget(label("批量护肝", "h3"))
        self.factor = QDoubleSpinBox()
        self.factor.setRange(0, 1000000)
        self.factor.setDecimals(2)
        self.factor.setValue(10)
        self.factor.setFixedWidth(90)
        r2.addWidget(self.factor)
        b1 = button("选中×", "zap", tip="把选中的数值字段乘以倍数")
        b1.clicked.connect(lambda: self._bulk("mul"))
        r2.addWidget(b1)
        b2 = button("全部×", "sparkle", tip="把全部数值字段乘以倍数")
        b2.clicked.connect(lambda: self._bulk("mul_all"))
        r2.addWidget(b2)
        r2.addStretch(1)
        r3 = ops.row(9)
        b3 = button("设为", "edit")
        b3.clicked.connect(lambda: self._bulk("set"))
        r3.addWidget(b3)
        add = button("新增条目", "plus")
        add.clicked.connect(self.add_entry)
        r3.addWidget(add)
        reset = button("清空草稿", "refresh")
        reset.clicked.connect(self.clear_drafts)
        r3.addWidget(reset)
        r3.addStretch(1)
        outer.addWidget(ops)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setMinimumWidth(0)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("数据文件 / 分组")
        self.tree.setMinimumWidth(190)
        self.tree.setMaximumWidth(320)
        self.tree.itemClicked.connect(self._on_tree)
        split.addWidget(self.tree)
        self.table = ModernTable(headers=["字段", "这是什么 / 改了会怎样", "当前值",
                                          "新值（双击编辑）", "来源文件"])
        self.table.setMinimumWidth(320)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.table.set_column_ratios([0.17, 0.42, 0.10, 0.14, 0.17])
        split.addWidget(self.table)
        split.setSizes([210, 900])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        outer.addWidget(split, 1)

        # 字段详情：把「这个值到底是什么」讲清楚，这是敢下手的前提
        self.detail = Card(padding=11, soft=True)
        self.detail.setMaximumHeight(118)
        self.detail.body.setSpacing(4)
        self.detail_title = label("选中一行查看字段说明", "h3")
        self.detail.body.addWidget(self.detail_title)
        self.detail_path = label("", "muted")
        self.detail_path.setWordWrap(True)
        self.detail.body.addWidget(self.detail_path)
        self.detail_text = QLabel("")
        self.detail_text.setWordWrap(True)
        self.detail_text.setProperty("tone", "soft")
        self.detail.body.addWidget(self.detail_text)
        self.detail.body.addStretch(1)
        outer.addWidget(self.detail)

        self.status = label("尚未载入数据", "muted")
        outer.addWidget(self.status)

    # ------------------------------------------------------------ data
    def load(self, parsed: list[ParsedFile], report=None):
        self.parsed = [p for p in parsed if p.fields or p.error]
        self.by_path = {p.path: p for p in self.parsed}
        self.fields = [f for p in self.parsed for f in p.fields]
        self.drafts.clear()
        self._build_tree()
        self.refresh_table()
        files = len({p.path for p in self.parsed if p.fields})
        errs = len([p for p in self.parsed if p.error])
        self.sub.setText(f"{files} 个数据文件 · {len(self.fields):,} 个字段"
                         + (f" · {errs} 个文件不支持已略过" if errs else ""))
        if report and getattr(report, "root", ""):
            self._root = report.root
        self.report = report
        if report and getattr(report, "headline", ""):
            self.guide_text.setText(report.headline +
                                    "  找不到金币 / 阳光？它们在运行内存里，请到「内存修改」页按数值扫描。")
        else:
            self.guide_text.setText("先扫描一个游戏目录，HG 会告诉你哪些字段值得改；"
                                    "运行时数值请到「内存修改」页。")

    def _build_tree(self):
        self.tree.clear()
        groups: dict[str, list[Field]] = defaultdict(list)
        for f in self.fields:
            groups[f.group].append(f)
        roles = {os.path.basename(p.path): p.meta.get("role", "") for p in self.parsed}
        root = QTreeWidgetItem(self.tree, [f"全部字段 ({len(self.fields)})"])
        root.setData(0, Qt.UserRole, "")
        order = sorted(groups.items(),
                       key=lambda kv: -sum(1 for f in kv[1] if f.tier == "recommended"))
        for g, fs in order:
            rec = sum(1 for f in fs if f.tier == "recommended")
            suffix = f"  ★{rec}" if rec else ""
            it = QTreeWidgetItem(root, [f"{g}{suffix}  ({len(fs)})"])
            it.setToolTip(0, f"{roles.get(g, '')} · 推荐字段 {rec} 个 · 共 {len(fs)} 个字段")
            it.setData(0, Qt.UserRole, g)
        self.tree.expandAll()
        self._filter_group = ""

    def _on_tree(self, item, col):
        self._filter_group = item.data(0, Qt.UserRole) or ""
        self.refresh_table()

    def _passes(self, f: Field) -> bool:
        scope = self.scope.currentData()
        if scope == "recommended" and f.tier != "recommended":
            return False
        if scope == "editable" and f.tier in ("noise", "readonly"):
            return False
        if scope == "noise" and f.tier not in ("noise", "readonly"):
            return False
        q = self.search.text().strip().lower()
        if q and q not in (f"{f.path} {f.label} {f.group} {f.display_name} "
                           f"{f.meaning} {f.context} {f.display_value}").lower():
            return False
        cat = self.cat.currentData()
        if cat and f.semantic != cat:
            return False
        if self.only_num.isChecked() and not f.is_number:
            return False
        if self.only_edit.isChecked() and f.id not in self.drafts:
            return False
        if getattr(self, "_filter_group", "") and f.group != self._filter_group:
            return False
        return True

    def refresh_table(self):
        self._loading = True
        c = palette()
        sel = [f for f in self.fields if self._passes(f)]
        shown = sel[:MAX_ROWS]
        self.rows = shown
        self.table.setRowCount(len(shown))
        for i, f in enumerate(shown):
            new = self.drafts.get(f.id)
            brief = f.meaning or "—"
            if len(brief) > 64:
                brief = brief[:63] + "…"
            cells = [f.display_name or f.label or f.path, brief,
                     f.display_value, "" if new is None else str(new),
                     os.path.basename(f.source)]
            for j, txt in enumerate(cells):
                it = QTableWidgetItem(txt)
                it.setToolTip(f"{f.path}\n{f.source}\n\n{f.advice}")
                if j == 0:
                    it.setData(Qt.UserRole, f.id)
                    if f.tier == "recommended":
                        it.setForeground(QColor(c["primary_deep"]))
                        ft = QFont()
                        ft.setWeight(QFont.DemiBold)
                        it.setFont(ft)
                elif j == 1:
                    it.setForeground(QColor(c["muted"]))
                elif j == 3:
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                    if f.id in self.drafts:
                        it.setForeground(QColor(c["green"]))
                        ft = QFont()
                        ft.setWeight(QFont.DemiBold)
                        it.setFont(ft)
                    if not f.writable:
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                        it.setText("只读")
                        it.setForeground(QColor(c["muted"]))
                elif j == 4:
                    it.setForeground(QColor(c["muted"]))
                self.table.setItem(i, j, it)
        self._loading = False
        self._update_status()

    def _update_status(self):
        n = len(self.drafts)
        rec = sum(1 for f in self.fields if f.tier == "recommended")
        self.status.setText(f"显示 {len(self.rows):,} / {len(self.fields):,} 个字段"
                            f"（推荐 {rec:,} 个）· 待修改 {n} 项 · "
                            + ("改动会先自动备份并回读校验" if n else "双击「新值」列即可编辑"))
        self.apply_btn.setEnabled(n > 0)

    def _show_detail(self):
        rows = {ix.row() for ix in self.table.selectedIndexes()}
        if not rows:
            self.detail_title.setText("选中一行查看字段说明")
            self.detail_path.setText("")
            self.detail_text.setText("")
            return
        r = min(rows)
        if r >= len(self.rows):
            return
        f = self.rows[r]
        self.detail_title.setText(f"{f.display_name or f.label}  ·  {f.tier_label}"
                                  + (f"  ·  {label_of(f.semantic)}" if f.semantic else ""))
        self.detail_path.setText(f"位置：{f.context or '—'}  ›  {f.path}     |     文件：{f.source}")
        self.detail_text.setText(f"{f.meaning}\n{f.advice}")

    def _on_item_changed(self, item):
        if self._loading or item.column() != 3:
            return
        fid = self.table.item(item.row(), 0).data(Qt.UserRole)
        f = next((x for x in self.rows if x.id == fid), None)
        if not f or not f.writable:
            return
        txt = item.text().strip()
        if not txt:
            self.drafts.pop(fid, None)
        else:
            try:
                self.drafts[fid] = coerce_value(txt, f.kind)
            except ValueError as e:
                self._loading = True
                old = self.drafts.get(fid)
                item.setText("" if old is None else str(old))
                self._loading = False
                self.status.setText(f"输入无效：{e}")
                return
        self._paint_draft(item, f)
        self._update_status()

    def _paint_draft(self, item, f: Field):
        c = palette()
        if f.id in self.drafts:
            item.setForeground(QColor(c["green"]))
            ft = QFont()
            ft.setWeight(QFont.DemiBold)
            item.setFont(ft)
        else:
            item.setForeground(QColor(c["text"]))
            item.setFont(QFont())

    # ------------------------------------------------------------ bulk
    def _bulk(self, mode: str):
        c = palette()
        if mode == "set":
            from PySide6.QtWidgets import QInputDialog
            txt, ok = QInputDialog.getText(self, "批量设值", "把选中行的新值统一设为：")
            if not ok:
                return
            targets = self._selected_number_fields()
            for f in targets:
                try:
                    self.drafts[f.id] = coerce_value(txt, f.kind)
                except ValueError:
                    pass
        elif mode == "mul_all":
            targets = [f for f in self.rows if f.is_number and f.writable]
        else:
            targets = self._selected_number_fields()
        if mode in ("mul", "mul_all"):
            k = self.factor.value()
            for f in targets:
                try:
                    v = float(f.value) * k
                    self.drafts[f.id] = int(round(v)) if f.kind == FieldKind.INT else round(v, 4)
                except (TypeError, ValueError):
                    pass
        self.refresh_table()

    def _selected_number_fields(self) -> list[Field]:
        ids = {self.table.item(r, 0).data(Qt.UserRole)
               for r in set(ix.row() for ix in self.table.selectedIndexes())}
        return [f for f in self.rows if f.id in ids and f.is_number and f.writable]

    def clear_drafts(self):
        self.drafts.clear()
        self.refresh_table()

    def refresh_theme(self):
        self.refresh_table()

    # ------------------------------------------------------------ apply
    def edits(self) -> list[Edit]:
        out = []
        lookup = {f.id: f for f in self.fields}
        for fid, v in self.drafts.items():
            f = lookup.get(fid)
            if f and v != f.value:
                e = Edit(fid, f.value, v, f)
                out.append(e)
        return out

    def apply_changes(self):
        edits = self.edits()
        if not edits:
            return
        files = sorted({e.field.source for e in edits})
        box = QMessageBox(self)
        box.setWindowTitle("确认应用修改")
        box.setIcon(QMessageBox.Question)
        box.setText(f"即将修改 {len(edits)} 个字段，涉及 {len(files)} 个文件。")
        detail = ("HG 会先创建完整备份，再按原格式写回并逐个回读校验；"
                  "任一步失败会自动还原。\n\n涉及文件：\n" +
                  "\n".join("· " + os.path.basename(p) for p in files[:12]))
        box.setInformativeText(detail)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.button(QMessageBox.Ok).setText("备份并应用")
        box.button(QMessageBox.Cancel).setText("再想想")
        if box.exec() != QMessageBox.Ok:
            return
        res = apply_edits(self.parsed, edits, getattr(self, "_root", ""),
                          self.cfg.get("backup_dir", ""), dry_run=False)
        self.applied.emit(res)
        if res.ok:
            self.clear_drafts()

    def add_entry(self):
        if not self.parsed:
            QMessageBox.information(self, "提示", "请先扫描一个游戏目录")
            return
        dlg = AddEntryDialog(self.parsed, self)
        if dlg.exec() != QDialog.Accepted:
            return
        data = dlg.result_data()
        if not data:
            return
        path, key, value, kind = data
        if not key:
            QMessageBox.warning(self, "提示", "请填写键名")
            return
        from ...core.writers import add_entry, AddResult
        res = add_entry(self.by_path.get(path), key, value, kind,
                        self.cfg.get("backup_dir", ""))
        if res.ok:
            QMessageBox.information(self, "已添加",
                                    f"已在 {os.path.basename(path)} 中追加 {key}。\n"
                                    f"{res.message}\n正在重新载入字段列表…")
            self.reparse.emit()
        else:
            QMessageBox.warning(self, "无法添加", res.message)
