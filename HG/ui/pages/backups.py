"""备份页：查看快照、一键还原、清理。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QMessageBox, QVBoxLayout, QWidget,
                               QTableWidgetItem)

from ...core.backup import DEFAULT_DIR, delete_backup, list_backups, readable_size, restore
from ..theme import palette
from ..widgets.common import Card, ModernTable, button, label, tag, icon


class BackupsPage(QWidget):
    changed = Signal()

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(34, 28, 34, 26)
        outer.setSpacing(16)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(label("备份与还原", "title"))
        col.addWidget(label("每次写入前自动创建快照。误改了？选中一条，一键还原。", "subtitle"))
        head.addLayout(col, 1)
        row = QHBoxLayout()
        self.open_dir = button("打开备份目录", "folder")
        self.open_dir.clicked.connect(self._open_dir)
        self.refresh_btn = button("刷新", "refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        row.addWidget(self.open_dir)
        row.addWidget(self.refresh_btn)
        head.addLayout(row)
        outer.addLayout(head)

        card = Card(padding=12)
        r = card.row(10)
        r.addWidget(label("快照列表", "h3"), 1)
        self.restore_btn = button("一键还原", "refresh", "primary")
        self.restore_btn.clicked.connect(self._restore)
        r.addWidget(self.restore_btn)
        self.del_btn = button("删除所选", "trash", "danger")
        self.del_btn.clicked.connect(self._delete)
        r.addWidget(self.del_btn)
        self.table = ModernTable(headers=["创建时间", "说明", "文件数", "大小", "游戏根目录"])
        self.table.set_column_ratios([0.18, 0.30, 0.10, 0.10, 0.32])
        self.table.setMinimumHeight(340)
        card.body.addWidget(self.table)
        outer.addWidget(card, 1)

        tip = Card(padding=14)
        tip.setProperty("card", "soft")
        tip.body.addWidget(label("还原会把快照里的文件原样覆盖回游戏目录，游戏运行中请勿操作。", "muted"))
        outer.addWidget(tip)
        self._dir = cfg.get("backup_dir", DEFAULT_DIR)
        self.refresh()

    def _open_dir(self):
        os.makedirs(self._dir, exist_ok=True)
        os.startfile(self._dir)

    def _entries(self):
        return list_backups(self.cfg.get("backup_dir", DEFAULT_DIR))

    def _selected(self):
        rows = set(ix.row() for ix in self.table.selectedIndexes())
        if not rows:
            return None
        entries = self._entries()
        r = sorted(rows)[0]
        return entries[r] if r < len(entries) else None

    def refresh(self):
        entries = self._entries()
        self.table.setRowCount(len(entries))
        c = palette()
        for i, e in enumerate(entries):
            vals = [e.created, e.reason or "自动备份", str(len(e.files)),
                    readable_size(e.size), e.root]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(e.id)
                if j == 0:
                    it.setForeground(QColor(c["primary_deep"]))
                self.table.setItem(i, j, it)

    def refresh_theme(self):
        self.refresh()

    def _restore(self):
        e = self._selected()
        if not e:
            QMessageBox.information(self, "提示", "请先选中一条快照")
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("确认还原")
        box.setText(f"将用 {e.created} 的快照覆盖 {len(e.files)} 个文件。")
        box.setInformativeText("正在运行游戏时请勿还原。此操作会覆盖当前文件，建议先确认没有未保存的改动。")
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.button(QMessageBox.Ok).setText("确认还原")
        if box.exec() != QMessageBox.Ok:
            return
        ok, errs = restore(e, self.cfg.get("backup_dir", DEFAULT_DIR))
        QMessageBox.information(self, "还原完成",
                                f"已还原 {ok} 个文件。" + ("\n" + "\n".join(errs[:5]) if errs else ""))
        self.changed.emit()

    def _delete(self):
        e = self._selected()
        if not e:
            QMessageBox.information(self, "提示", "请先选中一条快照")
            return
        if QMessageBox.question(self, "删除快照", f"删除 {e.created} 的备份？此操作不可撤销。",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        delete_backup(e, self.cfg.get("backup_dir", DEFAULT_DIR))
        self.refresh()


from PySide6.QtGui import QColor
