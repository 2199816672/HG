"""内存修改页：首次扫描 → 数值变化 → 再次扫描 → 写入 / 锁定。

支持三分类进程选择（真实应用图标）、所有类型一起扫描、未知初始值、
大于/小于/介于、可写/可执行/写时拷贝、对齐与地址范围、扫描时暂停游戏。
针对「改了又变回去」提供多副本批量写入、回写检测、写回频率与只读页自动解除保护；
针对「数值被变换存储」提供常见换算与自动尝试。
不修改 exe，也不碰任何受保护组件。
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, QThread, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileIconProvider,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget)

from ...core import debugger as dbg_mod
from ...core import memory as mem
from ...core import speed as speed_mod
from ..icons import icon
from ..pointer_dialog import PointerDialog
from ..process_picker import ProcessPickerDialog
from ..theme import palette
from ..widgets.common import (C, Card, ModernTable, NoWheelComboBox,
                              NoWheelDoubleSpinBox, button, hline, icon_button,
                              label, tag)

MAX_ROWS = 2000
TYPE_SHORT = {"int32": "i32", "uint32": "u32", "int64": "i64", "float": "f32",
              "double": "f64", "int16": "i16", "uint16": "u16", "byte": "i8",
              "ubyte": "u8"}
NEXT_ONLY = {"gt_prev", "lt_prev", "changed", "unchanged"}
WRITE_ALL_LIMIT = 5000
MAX_FROZEN = 200
TRANSFORM_SHORT = {
    "raw": "原始", "mul2": "×2", "mul4": "×4", "mul8": "×8", "mul10": "×10",
    "mul100": "×100", "div2": "÷2", "div10": "÷10", "div100": "÷100",
    "add1": "+1", "add100": "+100",
    "sub1": "-1", "sub100": "-100", "xor1": "xor1", "xorff": "xorFF",
    "invert": "取反", "neg": "取负", "swap16": "SW16", "swap32": "SW32",
    "mul3": "×3", "mul5": "×5", "mul16": "×16", "mul20": "×20", "mul50": "×50",
    "mul1000": "×1000", "div3": "÷3", "div4": "÷4", "div5": "÷5",
    "div16": "÷16", "div20": "÷20", "div50": "÷50", "div1000": "÷1000",
    "add10": "+10", "custom_add": "+K", "xor2": "xor2", "xor7": "xor7",
    "xor7f": "xor7F", "xor_custom": "xorK", "bcd": "BCD",
}

# 下拉菜单只放短标签，长说明放到 tooltip，避免 39 项撑成一整屏。
TRANSFORM_GROUPS = (
    ("自动 / 原始", (
        ("auto", "自动尝试（推荐）"),
        ("raw", "原始值"),
    )),
    ("倍乘 / 倍除", (
        ("mul2", "×2 存储"), ("mul3", "×3 存储"), ("mul4", "×4 存储"),
        ("mul5", "×5 存储"), ("mul8", "×8 存储"),
        ("mul10", "×10 存储"), ("mul16", "×16 存储"), ("mul20", "×20 存储"),
        ("mul50", "×50 存储"), ("mul100", "×100 存储"), ("mul1000", "×1000 存储"),
        ("div2", "÷2 存储"), ("div3", "÷3 存储"), ("div4", "÷4 存储"),
        ("div5", "÷5 存储"), ("div10", "÷10 存储"), ("div16", "÷16 存储"),
        ("div20", "÷20 存储"), ("div50", "÷50 存储"), ("div100", "÷100 存储"),
        ("div1000", "÷1000 存储"),
    )),
    ("偏移", (
        ("add1", "+1 存储"), ("add10", "+10 存储"), ("add100", "+100 存储"),
        ("sub1", "-1 存储"), ("sub100", "-100 存储"),
        ("custom_add", "自定义 +K"),
    )),
    ("异或 / 位运算", (
        ("xor1", "异或 1"), ("xor2", "异或 2"), ("xor7", "异或 7"),
        ("xor7f", "异或 0x7F"), ("xorff", "异或 0xFF"),
        ("xor_custom", "自定义异或 K"),
        ("invert", "按位取反"), ("neg", "取负数"),
        ("swap16", "16 位字节交换"), ("swap32", "32 位字节序交换"),
        ("bcd", "BCD 编码"),
    )),
)


def transform_detail(key: str) -> str:
    if key == "auto":
        return "自动尝试常见处理（不知道存储方式时先选它）"
    t = mem.TRANSFORMS.get(key)
    return t.label if t else key


def muted(text: str) -> QLabel:
    l = label(text)
    l.setProperty("tone", "muted_text")
    return l


class ValueEditDialog(QDialog):
    """双击候选地址后弹出的直接编辑框。"""

    def __init__(self, parent, addr: int, typ: str, key: str,
                 raw_value, display_value, dark: bool):
        super().__init__(parent)
        self.setWindowTitle(f"编辑地址 0x{addr:X}")
        self.setModal(True)
        self.setMinimumWidth(360)
        c = palette(dark)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)
        v.addWidget(label(f"0x{addr:X}", "h2"))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.addRow("数值类型", muted(TYPE_SHORT.get(typ, typ)))
        form.addRow("数值处理", muted(TRANSFORM_SHORT.get(key, key)))
        form.addRow("内存原值", muted("读取失败" if raw_value is None else mem.format_value(raw_value, typ)))
        form.addRow("当前显示值", muted(mem.format_value(display_value, typ)))
        v.addLayout(form)
        self.value_in = QLineEdit()
        self.value_in.setText("" if display_value is None else mem.format_value(display_value, typ))
        self.value_in.selectAll()
        form.addRow("改成", self.value_in)
        hint = muted("按游戏里显示的数字填写；程序会按该地址命中的处理方式换算后写入")
        hint.setWordWrap(True)
        v.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        self.write_btn = button("写入", "check", "primary")
        self.write_btn.clicked.connect(self._write_only)
        self.lock_btn = button("写入并锁定", "lock")
        self.lock_btn.clicked.connect(self._write_and_lock)
        row.addWidget(cancel)
        row.addWidget(self.write_btn)
        row.addWidget(self.lock_btn)
        v.addLayout(row)
        self.lock_requested = False

    def _write_only(self):
        self.lock_requested = False
        self.done(1)

    def _write_and_lock(self):
        self.lock_requested = True
        self.done(2)


class MemTask(QObject):
    """后台扫描 / 筛选，挂起游戏线程也只在后台线程内完成。"""
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, mode: str, pid: int, name: str, op: str, raw: str, raw2: str,
                 typ: str, options: mem.ScanOptions, addresses=None,
                 types=None, baseline=None, transform: str = "raw", transforms=None):
        super().__init__()
        self.mode, self.pid, self.name = mode, pid, name
        self.op, self.raw, self.raw2, self.typ = op, raw, raw2, typ
        self.options = options
        self.addresses = addresses or []
        self.types = types or {}
        self.baseline = baseline or {}
        self.transform = transform
        self.transforms = transforms or {}
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @Slot()
    def run(self):
        s = None
        suspended: list[int] = []
        try:
            s = mem.MemorySession(self.pid, self.name)
            if self.options.pause_game:
                suspended = mem.suspend_process(self.pid)
            found_keys: dict[int, str] = {}
            if self.mode == "first":
                addrs, types, baseline, truncated = s.scan_advanced(
                    self.op, self.raw, self.raw2, self.typ, self.options,
                    self.progress.emit, lambda: self._cancel,
                    transform=self.transform, transforms_out=found_keys)
            else:
                addrs = s.filter(self.addresses, self.typ, self.op,
                                 baseline=self.baseline, types=self.types,
                                 raw=self.raw, raw2=self.raw2,
                                 progress=self.progress.emit,
                                 cancel=lambda: self._cancel,
                                 transforms=self.transforms,
                                 transform=self.transform,
                                 transforms_out=found_keys)
                types = self.types
                baseline = s.read_values_mixed(addrs, types)
                truncated = False
            self.progress.emit(100, "完成")
            self.finished.emit({"addrs": addrs, "types": types,
                                "baseline": baseline, "truncated": truncated,
                                "transforms": found_keys,
                                "cancelled": self._cancel})
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if suspended:
                mem.resume_process(suspended)
            if s:
                s.close()


class MemoryPage(QWidget):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pid = 0
        self.pname = ""
        self.session: mem.MemorySession | None = None
        self.speed_ctl: speed_mod.SpeedController | None = None
        self.dbg: dbg_mod.DebugSession | None = None
        self.addresses: list[int] = []
        self.result_types: dict[int, str] = {}
        self.result_transforms: dict[int, str] = {}
        self.baseline: dict[int, object] = {}
        self.frozen: dict[int, object] = {}      # 地址 → 显示值（按当前数值处理换算后写回）
        self.revert_count = 0
        self.truncated = False
        self.thread: QThread | None = None
        self.task: MemTask | None = None
        self.history: list[dict] = []
        self.hint_name = ""
        self.scan_round = 0          # 累计扫描轮次，给用户明确的收敛反馈
        self._icon_provider = QFileIconProvider()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollAreaCompat(self)
        outer.addWidget(scroll)
        content = QWidget()
        content.setObjectName("PageContent")
        scroll.setObjectName("PageScroll")
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(30, 24, 30, 22)
        root.setSpacing(14)

        head = QHBoxLayout()
        hc = QVBoxLayout()
        hc.setSpacing(3)
        hc.addWidget(label("内存修改", "title"))
        hc.addWidget(label("存档里没有的数值，在这里按数值定位 · 仅本地进程", "subtitle"))
        head.addLayout(hc, 1)
        head.addWidget(tag("运行时数值", "purple"), 0, Qt.AlignTop)
        root.addLayout(head)

        # ① 进程 -----------------------------------------------------------
        pc = Card(padding=16)
        pr = pc.row(10)
        pr.addWidget(label("① 游戏进程", "h2"), 1)
        self.refresh_btn = icon_button("refresh", "重新读取进程列表")
        self.refresh_btn.clicked.connect(self._open_picker)
        pr.addWidget(self.refresh_btn)
        pr2 = pc.row(10)
        self.proc_icon = QLabel()
        self.proc_icon.setFixedSize(30, 30)
        self.proc_icon.setPixmap(icon("app", C("primary"), 28, 1.6).pixmap(30, 30))
        pr2.addWidget(self.proc_icon)
        pv = QVBoxLayout()
        pv.setSpacing(1)
        self.proc_name = label("尚未选择进程", "h3")
        self.proc_meta = muted("点击「选择进程」打开分类进程列表，按图标和窗口标题挑选")
        pv.addWidget(self.proc_name)
        pv.addWidget(self.proc_meta)
        pr2.addLayout(pv, 1)
        self.pick_btn = button("选择进程…", "search", "primary")
        self.pick_btn.clicked.connect(self._open_picker)
        pr2.addWidget(self.pick_btn)
        pc.body.addWidget(hline())
        self.proc_warn = muted("仅附加本地单机进程；加载 DRM / 反作弊的进程会被主动拒绝。")
        self.proc_warn.setWordWrap(True)
        pc.body.addWidget(self.proc_warn)
        root.addWidget(pc)

        # ② 扫描 -----------------------------------------------------------
        sc = Card(padding=16)
        sr = sc.row(9)
        sr.addWidget(label("② 扫描设置", "h2"), 1)
        self.undo_btn = button("撤销扫描", "refresh")
        self.undo_btn.setEnabled(False)
        self.undo_btn.setToolTip("回到上一次扫描前的候选列表；最多保留 12 步历史")
        self.undo_btn.clicked.connect(lambda: self._undo())
        sr.addWidget(self.undo_btn)
        self.reset_btn = button("重置")
        self.reset_btn.clicked.connect(lambda: self._reset())
        sr.addWidget(self.reset_btn)
        sc.body.addWidget(hline())

        g = QGridLayout()
        g.setHorizontalSpacing(9)
        g.setVerticalSpacing(9)
        g.setColumnStretch(1, 3)
        g.setColumnStretch(4, 2)
        g.addWidget(QLabel("数值"), 0, 0)
        self.value_in = QLineEdit()
        self.value_in.setPlaceholderText("游戏里当前显示的数值，例如 50")
        self.value_in.setToolTip("填游戏画面上看到的数字，不是内存里的原始值；勾选「十六进制」可按 0x 输入")
        g.addWidget(self.value_in, 0, 1)
        self.hex_box = QCheckBox("十六进制")
        self.hex_box.setToolTip("勾选后上面填的数值按十六进制解析，例如 0x64 等于十进制 100")
        g.addWidget(self.hex_box, 0, 2)
        self.value2_lbl = QLabel("到")
        self.value2_lbl.setVisible(False)
        g.addWidget(self.value2_lbl, 0, 3)
        self.value2_in = QLineEdit()
        self.value2_in.setPlaceholderText("上限")
        self.value2_in.setVisible(False)
        g.addWidget(self.value2_in, 0, 4)

        g.addWidget(QLabel("扫描类型"), 1, 0)
        self.op_box = NoWheelComboBox()
        for text, key, next_only in mem.SCAN_OPS:
            self.op_box.addItem(text + (" · 再次扫描" if next_only else ""), key)
        self.op_box.setMinimumWidth(150)
        self.op_box.setToolTip(
            "精确数值：填游戏里显示的值。未知初始值：不填数值，之后让数值变化再用「减少了/改变了」逐步收敛。")
        self.op_box.currentIndexChanged.connect(lambda _: self._on_op_changed())
        g.addWidget(self.op_box, 1, 1)
        g.addWidget(QLabel("数值类型"), 1, 2)
        self.type_box = NoWheelComboBox()
        self.type_box.addItem(mem.VALUE_TYPES["all"][0], "all")
        for key in ("int32", "uint32", "int64", "float", "double",
                    "int16", "uint16", "byte", "ubyte"):
            self.type_box.addItem(mem.VALUE_TYPES[key][0], key)
        self.type_box.setMinimumWidth(180)
        self.type_box.setToolTip("金币 / 阳光 / 生命多为「4 字节整数」；拿不准就选「所有类型」一起扫")
        g.addWidget(self.type_box, 1, 3, 1, 2)

        g.addWidget(QLabel("数值处理"), 2, 0)
        self.transform_box = NoWheelComboBox()
        group_font = QFont()
        group_font.setPointSize(9)
        group_font.setWeight(QFont.DemiBold)
        for group_name, items in TRANSFORM_GROUPS:
            if self.transform_box.count():
                # 不用系统分隔线（颜色不跟随主题），改成分组标题：不可选、走主题色
                gi = self.transform_box.count()
                self.transform_box.addItem(f"  {group_name}")
                self.transform_box.setItemData(gi, group_font, Qt.FontRole)
                gitem = self.transform_box.model().item(gi)
                if gitem is not None:
                    gitem.setEnabled(False)
            for key, short in items:
                idx = self.transform_box.count()
                self.transform_box.addItem(short, key)
                self.transform_box.setItemData(idx, transform_detail(key), Qt.ToolTipRole)
        self.transform_box.setCurrentIndex(0)
        self.transform_box.setMinimumWidth(240)
        self.transform_box.setMaximumWidth(360)
        self.transform_box.view().setMaximumHeight(360)
        self.transform_box.view().setMinimumWidth(280)
        self.transform_box.setToolTip("不知道存储方式就保持「自动尝试（推荐）」")
        self.transform_box.currentIndexChanged.connect(lambda _: self._on_transform_changed())
        g.addWidget(self.transform_box, 2, 1, 1, 4)

        g.addWidget(QLabel("自定义键 K"), 3, 0)
        self.key_in = QLineEdit("0x5A")
        self.key_in.setPlaceholderText("异或填 0x5A；偏移填 100，可填负数")
        self.key_in.setMaximumWidth(220)
        self.key_in.setVisible(False)
        g.addWidget(self.key_in, 3, 1)
        self.key_hint = muted("仅在选「自定义异或 / 自定义偏移」时启用")
        self.key_hint.setVisible(False)
        g.addWidget(self.key_hint, 3, 2, 1, 3)

        self.first_btn = button("首次扫描", "search", "primary")
        self.first_btn.setToolTip("在整个进程里按当前条件找一遍候选；每次开始新一轮都点它")
        self.first_btn.clicked.connect(lambda: self._start("first"))
        self.next_btn = button("再次扫描", "refresh")
        self.next_btn.setToolTip("只在上次候选里继续筛；可在游戏里改变数值后反复点击，逐步缩小范围")
        self.next_btn.clicked.connect(lambda: self._start("next"))
        action_row = QHBoxLayout()
        action_row.setSpacing(9)
        action_row.addStretch(1)
        action_row.addWidget(self.first_btn)
        action_row.addWidget(self.next_btn)
        g.addLayout(action_row, 4, 0, 1, 5)
        sc.body.addLayout(g)
        note = muted("不知道处理方式就先选「自动尝试」。仍找不到时，按常见规律手动试："
                     "×2 / ×10 / ÷2、±偏移、XOR 固定值、字节交换、BCD；选中自定义方式后填下方 K。")
        note.setWordWrap(True)
        sc.body.addWidget(note)

        opts = QGroupBox("内存扫描选项")
        og = QGridLayout(opts)
        og.setHorizontalSpacing(10)
        og.setVerticalSpacing(8)
        self.writable = QCheckBox("可写")
        self.writable.setChecked(True)
        self.writable.setToolTip("只扫描可写内存；数值类数据基本都在这里，建议保持勾选")
        self.executable = QCheckBox("可执行")
        self.executable.setToolTip("连代码段一起扫描，通常不需要，会让结果变多")
        self.cow = QCheckBox("写时拷贝")
        self.cow.setToolTip("包含写时拷贝的私有内存；某些游戏的数值在这里，默认关闭")
        self.fast = QCheckBox("快速扫描")
        self.fast.setChecked(True)
        self.fast.setToolTip("按下面的对齐值跳着扫，快很多；找不到时取消勾选改为逐字节扫描")
        self.fast.stateChanged.connect(lambda _: self._on_fast_changed())
        self.pause_game = QCheckBox("扫描时暂停游戏")
        self.pause_game.setToolTip("扫描期间短暂挂起游戏线程，避免数值边扫边变导致漏掉；游戏会短暂无响应")
        og.addWidget(self.writable, 0, 0)
        og.addWidget(self.executable, 0, 1)
        og.addWidget(self.cow, 0, 2)
        og.addWidget(self.fast, 0, 3)
        og.addWidget(self.pause_game, 0, 4)
        og.addWidget(QLabel("对齐"), 1, 0)
        self.align_box = NoWheelComboBox()
        for a in (1, 2, 4, 8, 16):
            self.align_box.addItem(f"{a} 字节", a)
        self.align_box.setCurrentIndex(2)
        og.addWidget(self.align_box, 1, 1)
        og.addWidget(QLabel("起始"), 1, 2)
        self.start_in = QLineEdit("0")
        self.start_in.setPlaceholderText("0 = 不限")
        self.start_in.setMaximumWidth(150)
        og.addWidget(self.start_in, 1, 3)
        og.addWidget(QLabel("结束"), 1, 4)
        self.end_in = QLineEdit("0")
        self.end_in.setPlaceholderText("0 = 不限")
        self.end_in.setMaximumWidth(150)
        og.addWidget(self.end_in, 1, 5)
        self.pause_write = QCheckBox("写入时暂停游戏（数值刚改就被覆盖时勾选）")
        self.pause_write.setToolTip("写入瞬间短暂挂起目标线程，写完立刻恢复；不会暂停 HG 自己")
        og.addWidget(self.pause_write, 2, 0, 1, 4)
        sc.body.addWidget(opts)

        pg = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(8)
        pg.addWidget(self.progress, 1)
        self.progress_lbl = muted("先选择游戏进程，再输入数值开始扫描")
        self.progress_lbl.setWordWrap(True)
        pg.addWidget(self.progress_lbl, 3)
        sc.body.addLayout(pg)
        root.addWidget(sc)

        # ③ 候选 -----------------------------------------------------------
        rc = Card(padding=16)
        rr = rc.row(9)
        rr.addWidget(label("③ 候选地址", "h2"), 1)
        self.live_box = QCheckBox("实时刷新")
        self.live_box.setChecked(True)
        self.live_box.setToolTip("定时读取候选地址的当前值；双击一行可直接编辑")
        rr.addWidget(self.live_box)
        self.count_tag = tag("0 个候选", "primary")
        rr.addWidget(self.count_tag)
        rc.body.addWidget(hline())
        self.result_table = ModernTable(headers=["内存地址", "类型", "处理", "实时当前值", "状态"])
        self.result_table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.result_table.set_column_ratios([0.23, 0.10, 0.12, 0.25, 0.30])
        self.result_table.setMinimumHeight(210)
        rc.body.addWidget(self.result_table)
        wr = rc.row(9)
        wr.addWidget(QLabel("写入新值"))
        self.write_in = QLineEdit()
        self.write_in.setPlaceholderText("游戏里显示的值，程序会按「处理」自动换算")
        self.write_in.setMaximumWidth(210)
        wr.addWidget(self.write_in)
        self.write_btn = button("写入选中行", "check", "primary")
        self.write_btn.setToolTip("把上面的数值写入当前选中的地址；写入前会短暂挂起（若已勾选）")
        self.write_btn.clicked.connect(lambda: self._apply(False))
        wr.addWidget(self.write_btn)
        self.write_all_btn = button("写入全部候选", "edit")
        self.write_all_btn.setToolTip("数值有多个副本时一次全写入；最多 5000 个地址")
        self.write_all_btn.clicked.connect(lambda: self._apply(True))
        wr.addWidget(self.write_all_btn)
        self.check_btn = button("检查是否被改回", "refresh")
        self.check_btn.setToolTip("对比已写入地址与刚写入的值，找出被游戏自动改回的地址")
        self.check_btn.clicked.connect(self._check_reverted)
        wr.addWidget(self.check_btn)
        wr.addStretch(1)
        wr2 = rc.row(7)
        self.freeze_box = QCheckBox("锁定（持续写回）")
        self.freeze_box.setToolTip("按下面的频率反复写回，防止数值被游戏改回；关闭游戏前记得取消")
        self.freeze_box.stateChanged.connect(self._on_freeze)
        wr2.addWidget(self.freeze_box)
        wr2.addWidget(QLabel("写回频率"))
        self.freq_box = NoWheelComboBox()
        for ms in (25, 50, 100, 200, 400):
            self.freq_box.addItem(f"{ms} ms", ms)
        self.freq_box.setCurrentIndex(2)
        self.freq_box.currentIndexChanged.connect(lambda _: self._on_freq_changed())
        wr2.addWidget(self.freq_box)
        lock_tip = muted("改完就变回去：勾选锁定或写入全部候选")
        lock_tip.setWordWrap(True)
        wr2.addWidget(lock_tip)
        self.pointer_btn = button("指针链…")
        self.pointer_btn.setToolTip("目标地址每次启动都变化时，反向追踪指向它的指针链")
        self.pointer_btn.clicked.connect(self._open_pointer)
        wr2.addWidget(self.pointer_btn)
        wr2.addStretch(1)
        self.status = muted("选中一行后可写入；候选太多时先在游戏里改变数值再「再次扫描」")
        self.status.setWordWrap(True)
        rc.body.addWidget(self.status)
        root.addWidget(rc)

        # ④ 游戏速度 -------------------------------------------------------
        vc = Card(padding=16)
        vr = vc.row(9)
        vr.addWidget(label("④ 游戏速度", "h2"), 1)
        self.speed_box = NoWheelDoubleSpinBox()
        self.speed_box.setRange(0.0, 500.0)
        self.speed_box.setDecimals(2)
        self.speed_box.setSingleStep(0.25)
        self.speed_box.setSuffix(" x")
        self.speed_box.setValue(1.0)
        self.speed_box.setToolTip("0 = 完全暂停；小于 1 为慢放；大于 1 为加速，最高 500 倍")
        vr.addWidget(self.speed_box)
        self.speed_apply = button("应用", "zap", "primary")
        self.speed_apply.clicked.connect(lambda: self._apply_speed())
        vr.addWidget(self.speed_apply)
        self.speed_reset = button("恢复正常")
        self.speed_reset.clicked.connect(lambda: self._apply_speed(1.0))
        vr.addWidget(self.speed_reset)
        vr.addStretch(1)
        vc.body.addWidget(hline())
        presets = QHBoxLayout()
        presets.setSpacing(6)
        presets.addWidget(QLabel("快捷"))
        for text, value in (("暂停 0x", 0.0), ("0.25x", 0.25), ("0.5x", 0.5),
                            ("正常 1x", 1.0), ("2x", 2.0), ("10x", 10.0),
                            ("100x", 100.0), ("500x", 500.0)):
            b = button(text)
            b.setMinimumWidth(0)
            b.clicked.connect(lambda _, v=value: self.speed_box.setValue(v))
            presets.addWidget(b)
        vc.body.addLayout(presets)
        sr = vc.row(9)
        sr.addWidget(QLabel("变速方案"))
        self.speed_strategy = NoWheelComboBox()
        for text, key in (("自动（推荐，先计时 API 再回退）", "auto"),
                          ("计时 API + Sleep", "timer"),
                          ("仅 Sleep 等待", "sleep"),
                          ("仅计时 API（不含 Sleep）", "tick"),
                          ("仅跳过 Sleep 入口（兼容旧游戏）", "inline"),
                          ("线程节流（仅 0~1x 慢放 / 0x 暂停）", "throttle")):
            self.speed_strategy.addItem(text, key)
        self.speed_strategy.setToolTip("加速不生效时：点「恢复正常」→ 换一个方案 → 再填倍率")
        sr.addWidget(self.speed_strategy)
        self.speed_probe = button("检测可用方案", "search")
        self.speed_probe.setToolTip("只读探测游戏加载了哪些计时 API，不会修改进程")
        self.speed_probe.clicked.connect(self._probe_speed)
        sr.addWidget(self.speed_probe)
        sr.addStretch(1)
        self.speed_status = muted("0 = 暂停进程；0~1 按比例慢放；1~500 加速。"
                                  "不同游戏依赖的计时方式不同：不生效时先恢复正常，再切换上方方案重试；"
                                  "改用固定帧率或服务器时间的游戏不支持本地变速。")
        self.speed_status.setWordWrap(True)
        vc.body.addWidget(self.speed_status)
        root.addWidget(vc)

        # ⑤ 本地调试 -------------------------------------------------------
        dc = Card(padding=16)
        dr = dc.row(9)
        dr.addWidget(label("⑤ 本地调试", "h2"), 1)
        self.dbg_attach = button("附加调试器", "play", "primary")
        self.dbg_attach.clicked.connect(self._attach_debug)
        dr.addWidget(self.dbg_attach)
        self.dbg_detach = button("释放")
        self.dbg_detach.setEnabled(False)
        self.dbg_detach.clicked.connect(self._close_debug)
        dr.addWidget(self.dbg_detach)
        dc.body.addWidget(hline())
        br = dc.row(8)
        br.addWidget(QLabel("监视地址"))
        self.dbg_addr = QLineEdit()
        self.dbg_addr.setPlaceholderText("默认取当前选中的候选地址")
        self.dbg_addr.setMaximumWidth(220)
        br.addWidget(self.dbg_addr)
        br.addWidget(QLabel("长度"))
        self.dbg_size = NoWheelComboBox()
        for n in (1, 2, 4, 8):
            self.dbg_size.addItem(str(n), n)
        self.dbg_size.setCurrentIndex(2)
        br.addWidget(self.dbg_size)
        br.addWidget(QLabel("触发"))
        self.dbg_trigger = NoWheelComboBox()
        self.dbg_trigger.addItem("被写入", "write")
        self.dbg_trigger.addItem("被读写", "readwrite")
        br.addWidget(self.dbg_trigger)
        self.dbg_watch = button("下断点", "lock")
        self.dbg_watch.setEnabled(False)
        self.dbg_watch.clicked.connect(self._set_debug_bp)
        br.addWidget(self.dbg_watch)
        self.dbg_clear = button("清除断点")
        self.dbg_clear.setEnabled(False)
        self.dbg_clear.clicked.connect(self._clear_debug_bp)
        br.addWidget(self.dbg_clear)
        br.addStretch(1)
        self.dbg_log = QTextEdit()
        self.dbg_log.setReadOnly(True)
        self.dbg_log.setFixedHeight(72)
        self.dbg_log.setPlaceholderText("附加后下断点，命中时会记录改写该地址的线程")
        dc.body.addWidget(self.dbg_log)
        dc.body.addWidget(muted("仅本地调试自有单机进程；不修改目标代码、不加载外部模块。"))
        root.addWidget(dc)
        root.addStretch(1)

        self.freeze_timer = QTimer(self)
        self.freeze_timer.setInterval(100)
        self.freeze_timer.timeout.connect(self._freeze_tick)
        self.live_timer = QTimer(self)
        self.live_timer.setInterval(250)
        self.live_timer.timeout.connect(self._live_tick)
        self.dbg_timer = QTimer(self)
        self.dbg_timer.setInterval(120)
        self.dbg_timer.timeout.connect(self._poll_debug)
        self.result_table.doubleClicked.connect(self._edit_row)
        self.result_table.itemSelectionChanged.connect(self._on_row_selected)
        self._set_busy(False)

    # ------------------------------------------------------------ processes
    def on_show(self):
        pass   # 进程列表改为按需在弹窗里拉取，避免每次切页都枚举窗口

    def set_hint(self, exe_name: str):
        """扫描完游戏目录后，让进程列表默认把同名进程排在最前。"""
        self.hint_name = (exe_name or "").split("/")[-1].split("\\")[-1].lower()

    def _open_picker(self):
        d = ProcessPickerDialog(self, bool(self.cfg.get("dark", False)), self.hint_name,
                                show_all=bool(self.cfg.get("show_all_processes", False)))
        if d.exec() != ProcessPickerDialog.Accepted or not d.selected:
            return
        p = d.selected
        allowed, blocks, warns = mem.check_process(p.pid, p.name)
        if not allowed:
            QMessageBox.warning(self, "已按合规边界拒绝",
                                "检测到受保护组件，HG 不会附加此进程：\n\n · " +
                                "\n · ".join(blocks[:6]))
            return
        try:
            self._close_debug()
            self._close_speed()
            if self.session:
                self.session.close()
            self.session = mem.MemorySession(p.pid, p.name)
        except mem.MemoryError_ as e:
            QMessageBox.warning(self, "附加失败", str(e))
            return
        self.pid, self.pname = p.pid, p.name
        self._reset(keep=True)
        self._set_process_badge(p)
        if self.live_box.isChecked():
            self.live_timer.start()
        self.progress_lbl.setText("已附加。输入游戏里当前显示的数值，点「首次扫描」")
        if warns:
            self.proc_warn.setText("附加成功，但检测到：" + "、".join(warns[:3]) +
                                   "。若该游戏需要联网或反作弊，请停止使用。")
        else:
            self.proc_warn.setText("已附加本地进程 · 不联网、不注入、不修改 exe。")

    def _set_process_badge(self, p: mem.ProcessInfo):
        ico = QIcon()
        if p.path:
            try:
                ico = self._icon_provider.icon(p.path)
            except Exception:
                pass
        if ico.isNull():
            ico = icon("app", C("primary"), 28, 1.6)
        self.proc_icon.setPixmap(ico.pixmap(30, 30))
        self.proc_name.setText(f"{p.name}  ·  PID {p.pid:X}")
        meta = p.title or p.path or "（路径不可读）"
        self.proc_meta.setText(meta[:110] + ("…" if len(meta) > 110 else ""))
        self.proc_meta.setToolTip(meta)

    # ------------------------------------------------------------ scan state
    def _history_push(self):
        if self.addresses:
            self.history.append({"addresses": list(self.addresses),
                                 "types": dict(self.result_types),
                                 "transforms": dict(self.result_transforms),
                                 "baseline": dict(self.baseline)})
            if len(self.history) > 12:
                self.history.pop(0)
        self.undo_btn.setEnabled(bool(self.history))

    def _undo(self):
        if not self.history:
            return
        state = self.history.pop()
        self.addresses = state["addresses"]
        self.result_types = state["types"]
        self.result_transforms = state.get("transforms", {})
        self.baseline = state["baseline"]
        self.truncated = False
        self.scan_round = max(0, self.scan_round - 1)
        self.undo_btn.setEnabled(bool(self.history))
        self.count_tag.setText(f"{len(self.addresses):,} 个候选 · 第 {self.scan_round} 轮")
        self._fill_results()
        self.progress_lbl.setText(f"已撤销上一次扫描，回到第 {self.scan_round} 轮的 "
                                  f"{len(self.addresses):,} 个候选")

    def _reset(self, keep=False):
        self.addresses = []
        self.result_types = {}
        self.result_transforms = {}
        self.baseline = {}
        self.frozen.clear()
        self.revert_count = 0
        self.freeze_box.setChecked(False)
        self.freeze_timer.stop()
        self.history.clear()
        self.undo_btn.setEnabled(False)
        self.result_table.setRowCount(0)
        self.scan_round = 0
        self.count_tag.setText("0 个候选")
        self.progress.setValue(0)
        self.truncated = False
        self._set_busy(False)
        if not keep:
            self.progress_lbl.setText("候选已清空，可以重新扫描")

    def _set_busy(self, busy: bool):
        has_session = bool(self.session and self.session.alive())
        has_rows = self.result_table.rowCount() > 0
        self.first_btn.setEnabled(has_session and not busy)
        self.next_btn.setEnabled(has_session and not busy and bool(self.addresses))
        self.write_btn.setEnabled(has_session and not busy and has_rows)
        self.write_all_btn.setEnabled(has_session and not busy and bool(self.addresses))
        self.check_btn.setEnabled(has_session and not busy and has_rows)
        self.pick_btn.setEnabled(not busy)
        self.undo_btn.setEnabled(not busy and bool(self.history))

    # ------------------------------------------------------------ scanning
    def _on_transform_changed(self):
        key = self.transform_box.currentData()
        custom = key in ("xor_custom", "custom_add")
        self.key_in.setVisible(custom)
        self.key_hint.setVisible(custom)
        if custom:
            self.key_in.setText("0x5A" if key == "xor_custom" else "100")
            self.progress_lbl.setText("填入游戏实际使用的固定值；十进制直接写，十六进制用 0x 开头")
        if key not in ("raw", "auto") and self._op() != "eq":
            i = self.op_box.findData("eq")
            if i >= 0:
                self.op_box.setCurrentIndex(i)
                self.progress_lbl.setText("数值换算只在「精确数值」下有意义，已自动切换扫描类型")
        elif key == "auto":
            self.progress_lbl.setText("自动尝试会多轮扫描；候选太多时可先限定地址范围或数值类型")

    def _on_op_changed(self):
        op = self.op_box.currentData()
        if op not in ("eq", "unknown") and self.transform_box.currentData() not in ("raw", "auto"):
            i = self.transform_box.findData("raw")
            if i >= 0:
                self.transform_box.setCurrentIndex(i)
                self.progress_lbl.setText("比较类扫描按内存原值进行，已把数值处理切回「原始数值」")
        is_between = op == "between"
        self.value2_in.setVisible(is_between)
        self.value2_lbl.setVisible(is_between)
        is_unknown = op == "unknown"
        self.value_in.setDisabled(is_unknown)
        self.hex_box.setDisabled(is_unknown)
        # 两个按钮职责固定：左侧永远是「首次扫描」，右侧永远是「再次扫描」。
        # 之前把左侧文案也改成「按此条件再次扫描」，但它内部仍走首次扫描逻辑，
        # 用户点了会被弹窗拒绝，误以为只能扫一次。
        self.first_btn.setText("首次扫描")
        self.next_btn.setText("按此条件再次扫描" if op in NEXT_ONLY else "再次扫描")
        self.next_btn.setToolTip(
            "保留当前候选，用新的数值/变化条件继续筛选；可以反复点击，每轮候选会更少"
            if op in NEXT_ONLY else
            "保留当前候选，按新填入的数值继续筛选；可以反复点击逐步收敛")

    def _op(self) -> str:
        return self.op_box.currentData()

    def _on_fast_changed(self):
        self.align_box.setEnabled(self.fast.isChecked())

    def _norm(self, text: str) -> str:
        s = (text or "").strip().replace(",", "")
        if s and self.hex_box.isChecked():
            try:
                return str(int(s, 16))
            except ValueError:
                pass
        return s

    def _scan_options(self) -> mem.ScanOptions | None:
        try:
            start = int(self.start_in.text().strip(), 0) or 0
            end = int(self.end_in.text().strip(), 0) or 0
        except ValueError:
            QMessageBox.warning(self, "地址范围不合法", "起始 / 结束地址请填十进制或 0x 开头的十六进制，0 表示不限")
            return None
        if start and end and end <= start:
            QMessageBox.warning(self, "地址范围不合法", "结束地址必须大于起始地址")
            return None
        pause = self.pause_game.isChecked()
        if pause and self.pid == os.getpid():
            QMessageBox.information(self, "不能暂停自身",
                                    "HG 不能挂起自己，否则界面会卡死。请取消勾选「扫描时暂停游戏」。")
            return None
        return mem.ScanOptions(writable=self.writable.isChecked(),
                               executable=self.executable.isChecked(),
                               copy_on_write=self.cow.isChecked(),
                               alignment=int(self.align_box.currentData())
                               if self.fast.isChecked() else 1,
                               start=start, end=end, pause_game=pause)

    def _start(self, mode: str):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        op = self._op()
        transform = self.transform_box.currentData() or "raw"
        if transform not in ("raw", "auto") and op != "eq":
            op = "eq"
            i = self.op_box.findData("eq")
            if i >= 0:
                self.op_box.setCurrentIndex(i)
        if mode == "next" and op == "unknown":
            # 未知初值之后的下一轮就是「值发生变化」
            op = "changed"
        if mode == "first" and op in NEXT_ONLY:
            # 首次扫描没有基准值：自动切回精确数值继续，而不是弹窗把用户挡回去。
            i = self.op_box.findData("eq")
            if i >= 0:
                self.op_box.setCurrentIndex(i)
            op = "eq"
            self.progress_lbl.setText(
                "「增加/减少/变化」需要上一轮基准值，已自动切回「精确数值」开始首扫；"
                "之后在游戏里改变数值，用右侧「再次扫描」反复收敛。")
        if mode == "next" and not self.addresses:
            QMessageBox.information(self, "没有候选", "请先做一次首次扫描")
            return
        if transform in ("xor_custom", "custom_add"):
            try:
                k = int(self.key_in.text().strip(), 0)
            except (TypeError, ValueError):
                QMessageBox.warning(self, "自定义键不合法",
                                    "请输入整数：十进制如 100，十六进制如 0x5A，偏移可填负数")
                return
            mem.set_custom_keys(k if transform == "xor_custom" else None,
                                k if transform == "custom_add" else None)
        raw = self._norm(self.value_in.text())
        raw2 = self._norm(self.value2_in.text())
        if op not in ("unknown",) and mode == "first" and not raw:
            QMessageBox.warning(self, "请输入数值", "输入游戏画面里当前显示的数字，或用「未知初始值」扫描")
            return
        if op == "between" and not raw2:
            QMessageBox.warning(self, "请输入上限", "「介于两者之间」需要填写上下限")
            return
        opts = self._scan_options()
        if opts is None:
            return
        self._history_push()
        self.task = MemTask(mode, self.pid, self.pname, op, raw, raw2,
                            self.type_box.currentData(), opts,
                            self.addresses, self.result_types, self.baseline,
                            transform=transform, transforms=self.result_transforms)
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
        self._set_busy(True)
        self.progress.setValue(0)
        self.progress_lbl.setText("正在扫描…（扫描时暂停游戏已生效则游戏会短暂无响应）"
                                  if opts.pause_game else "正在扫描…")
        self.thread.start()

    def _running(self) -> bool:
        try:
            return bool(self.thread and self.thread.isRunning())
        except RuntimeError:
            self.thread = None
            return False

    def _thread_done(self):
        self.thread = None
        self.task = None

    def _on_progress(self, pct: int, text: str):
        self.progress.setValue(max(0, min(100, pct)))
        self.progress_lbl.setText(text)

    def _on_failed(self, msg: str):
        self._set_busy(False)
        self.progress.setValue(0)
        self.progress_lbl.setText("扫描失败：" + msg)

    def _on_done(self, data: dict):
        self.addresses = data["addrs"]
        self.result_types = data["types"]
        self.result_transforms = data.get("transforms", {})
        self.baseline = data["baseline"]
        self.truncated = data["truncated"]
        self.revert_count = 0
        self.scan_round += 1
        n = len(self.addresses)
        self.count_tag.setText(f"{n:,} 个候选 · 第 {self.scan_round} 轮")
        self._fill_results()
        extra = "（已达上限，请改变数值后再次扫描）" if self.truncated else ""
        how = ""
        if self.result_transforms:
            tally: dict[str, int] = {}
            for key in self.result_transforms.values():
                tally[key] = tally.get(key, 0) + 1
            how = "；命中处理：" + "、".join(
                f"{TRANSFORM_SHORT.get(k, k)} {v}" for k, v in
                sorted(tally.items(), key=lambda kv: -kv[1])[:4])
        rnd = f"第 {self.scan_round} 轮 · "
        if n == 0:
            self.progress_lbl.setText(rnd + "没有匹配的候选。检查数值类型（金币通常是 4 字节整数），"
                                      "或换「未知初始值」扫描后让数值变化再筛；也可以把"
                                      "「数值处理」切成「自动尝试常见处理」。" + extra)
        else:
            if self._op() in NEXT_ONLY:
                guide = ("数值再变化时直接再点「按此条件再次扫描」，无需重新输入，"
                         "可反复多轮逐步收敛到几个地址；点错了可用「撤销扫描」回退。")
            else:
                guide = ("在游戏里让数值变化（如花掉一点金币），填新值点「再次扫描」，"
                         "可反复多轮，直到只剩几个地址；点错了可用「撤销扫描」回退。")
            self.progress_lbl.setText(rnd + f"找到 {n:,} 个候选。{extra}{how} " + guide)
        if data.get("cancelled"):
            self.progress_lbl.setText("扫描已中止，当前显示的是已找到的部分候选")

    def _fill_results(self):
        shown = self.addresses[:MAX_ROWS]
        self.result_table.setRowCount(len(shown))
        c = palette()
        current: dict[int, object] = {}
        if shown and self.session and self.session.alive():
            current = self.session.read_values_mixed(
                shown, {a: self.result_types.get(a, self.type_box.currentData()) for a in shown})
        for i, a in enumerate(shown):
            typ = self.result_types.get(a, self.type_box.currentData())
            key = self.result_transforms.get(a, "raw")
            raw_val = current.get(a, self.baseline.get(a))
            shown_val = mem.transform_display(raw_val, typ, key)
            status = "已锁定" if a in self.frozen else ("可写入" if raw_val is not None else "读取失败")
            cells = [f"0x{a:X}", TYPE_SHORT.get(typ, typ),
                     TRANSFORM_SHORT.get(key, key), mem.format_value(shown_val, typ), status]
            row_bg = QColor(c["card"] if i % 2 == 0 else c["table_alt"])
            for j, txt in enumerate(cells):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                it.setBackground(row_bg)
                if j == 0:
                    it.setData(Qt.UserRole, a)
                    it.setForeground(QColor(c["primary_deep"]))
                elif j == 4:
                    it.setForeground(QColor(c["green"] if a in self.frozen else c["text_soft"]))
                else:
                    it.setForeground(QColor(c["text"]))
                if j == 3 and key != "raw" and raw_val is not None:
                    it.setToolTip(f"内存原值：{mem.format_value(raw_val, typ)}")
                self.result_table.setItem(i, j, it)
        if len(self.addresses) > MAX_ROWS:
            self.status.setText(f"只显示前 {MAX_ROWS:,} 个地址，全部 {len(self.addresses):,} 个候选仍参与再次扫描")
        self._set_busy(False)

    def _on_row_selected(self):
        """选中一行时，把该地址的实时当前值写进状态栏。"""
        row = self.result_table.currentRow()
        if row < 0 or not self.result_table.item(row, 0):
            return
        addr = int(self.result_table.item(row, 0).data(Qt.UserRole))
        cell = self.result_table.item(row, 3)
        typ = self.result_types.get(addr, self.type_box.currentData())
        key = self.result_transforms.get(addr, "raw")
        shown = cell.text() if cell else mem.format_value(
            mem.transform_display(self.baseline.get(addr), typ, key), typ)
        self.status.setText(f"已选 0x{addr:X} · 实时当前值 {shown} · "
                            f"处理方式 {TRANSFORM_SHORT.get(key, key)}；双击可直接编辑")

    def _edit_row(self, index):
        """双击候选：直接弹出编辑框（也可写入并锁定）。"""
        row = index.row()
        if row < 0 or not self.result_table.item(row, 0):
            return
        addr = int(self.result_table.item(row, 0).data(Qt.UserRole))
        typ = self.result_types.get(addr, self.type_box.currentData())
        key = self.result_transforms.get(addr, "raw")
        raw = self.baseline.get(addr)
        display = mem.transform_display(raw, typ, key)
        dlg = ValueEditDialog(self, addr, typ, key, raw, display,
                              bool(self.cfg.get("dark", False)))
        code = dlg.exec()
        if code not in (1, 2):
            return
        value_text = self._norm(dlg.value_in.text())
        try:
            mem.parse_value(value_text, typ)
        except (ValueError, TypeError) as e:
            QMessageBox.warning(self, "数值不合法", str(e))
            return
        self.result_table.setCurrentCell(row, 0)
        self.write_in.setText(value_text)
        if code == 2 and not self.freeze_box.isChecked():
            self.freeze_box.setChecked(True)
        self._apply(False)

    def _live_tick(self):
        """定时批量回读可见候选，显示实时值并标出被游戏改写的行。"""
        if not self.live_box.isChecked() or self._running():
            return
        if not self.session or not self.session.alive():
            return
        rows = min(MAX_ROWS, self.result_table.rowCount())
        if not rows:
            return
        addrs: list[int] = []
        types: dict[int, str] = {}
        for r in range(rows):
            it = self.result_table.item(r, 0)
            if not it:
                continue
            a = int(it.data(Qt.UserRole))
            addrs.append(a)
            types[a] = self.result_types.get(a, self.type_box.currentData())
        if not addrs:
            return
        values = self.session.read_values_mixed(addrs, types)
        c = palette()
        for r in range(rows):
            it = self.result_table.item(r, 0)
            if not it:
                continue
            a = int(it.data(Qt.UserRole))
            raw = values.get(a)
            if raw is None:
                continue
            typ = types[a]
            key = self.result_transforms.get(a, "raw")
            shown = mem.transform_display(raw, typ, key)
            cell = self.result_table.item(r, 3)
            if cell:
                cell.setText(mem.format_value(shown, typ))
            state = self.result_table.item(r, 4)
            if state and a not in self.frozen:
                old = self.baseline.get(a)
                if old is not None and not self._same_number(old, raw):
                    state.setText("值已变化")
                    state.setForeground(QColor(c["amber"]))
                else:
                    state.setText("可写入")
                    state.setForeground(QColor(c["text_soft"]))

    # ------------------------------------------------------------ writing
    def _write_one(self, addr: int, display_value) -> tuple[bool, str]:
        if not self.session:
            return False, "尚未附加进程"
        typ = self.result_types.get(addr, self.type_box.currentData())
        key = self.result_transforms.get(addr, "raw")
        if self.pause_write.isChecked() and self.pid != os.getpid():
            tids = mem.suspend_process(self.pid)
            try:
                return self.session.write_value_ex(addr, typ, display_value, key)
            finally:
                mem.resume_process(tids)
        return self.session.write_value_ex(addr, typ, display_value, key)

    @staticmethod
    def _same_number(a, b) -> bool:
        if a is None or b is None:
            return False
        if isinstance(a, float) or isinstance(b, float):
            try:
                return abs(float(a) - float(b)) < 1e-6
            except (TypeError, ValueError):
                return False
        return a == b

    def _apply(self, all_rows: bool = False):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        raw = self._norm(self.write_in.text())
        if not raw:
            QMessageBox.warning(self, "请输入数值", "写入前请先填写想改成的值（按游戏里显示的数字填）")
            return

        if all_rows:
            self._apply_all(raw)
            return

        row = self.result_table.currentRow()
        if row < 0 or not self.result_table.item(row, 0):
            QMessageBox.information(self, "选择地址", "请先在候选表格里选中一行；或点「写入全部候选」")
            return
        addr = int(self.result_table.item(row, 0).data(Qt.UserRole))
        typ = self.result_types.get(addr, self.type_box.currentData())
        key = self.result_transforms.get(addr, "raw")
        try:
            val = mem.parse_value(raw, typ)
        except (ValueError, TypeError) as e:
            QMessageBox.warning(self, "数值不合法", str(e))
            return
        ok, detail = self._write_one(addr, val)
        if not ok:
            QMessageBox.warning(self, "写入失败", detail + "\n\n建议：勾选「写入时暂停游戏」后重试，"
                                "或换一个候选地址；若全部地址都失败，说明该数值只在游戏内部计算，"
                                "可改用锁定持续写回。")
            return
        stored = mem.transform_target(val, typ, key)
        self.baseline[addr] = stored
        self.result_table.item(row, 3).setText(mem.format_value(val, typ))
        self.result_table.item(row, 4).setText("已锁定" if addr in self.frozen else "已写入")
        if self.freeze_box.isChecked():
            if len(self.frozen) >= MAX_FROZEN and addr not in self.frozen:
                self.status.setText(f"锁定地址已达到 {MAX_FROZEN} 个上限，不再新增")
            else:
                self.frozen[addr] = val
                self.freeze_timer.start()
        self.status.setText(f"已写入 0x{addr:X} = {mem.format_value(val, typ)}（{detail}）；"
                            "正在回读确认…")
        QTimer.singleShot(350, lambda: self._verify_write(addr, typ, key, val))

    def _apply_all(self, raw: str):
        items: list[tuple[int, str, str, object]] = []
        invalid: list[str] = []
        for addr in self.addresses[:WRITE_ALL_LIMIT]:
            typ = self.result_types.get(addr, self.type_box.currentData())
            key = self.result_transforms.get(addr, "raw")
            try:
                val = mem.parse_value(raw, typ)
            except (ValueError, TypeError):
                invalid.append(f"0x{addr:X}（{typ} 无法表示）")
                continue
            items.append((addr, typ, key, val))
        if not items:
            QMessageBox.warning(self, "没有可写入的地址", "填写的数值对所有候选类型都不适用")
            return
        tids: list[int] = []
        if self.pause_write.isChecked() and self.pid != os.getpid():
            tids = mem.suspend_process(self.pid)
        try:
            ok_count, failures = self.session.write_many(
                items, lambda pct, text: self.progress_lbl.setText(text))
        finally:
            if tids:
                mem.resume_process(tids)
        for addr, typ, key, val in items:
            stored = mem.transform_target(val, typ, key)
            if stored is not None:
                self.baseline[addr] = stored
        if self.freeze_box.isChecked():
            for addr, typ, key, val in items[:MAX_FROZEN]:
                self.frozen[addr] = val
            self.freeze_timer.start()
        self._fill_results()
        self.status.setText(f"已写入 {ok_count}/{len(items)} 个候选"
                            + (f"（候选过多，只处理前 {WRITE_ALL_LIMIT:,} 个）"
                               if len(self.addresses) > WRITE_ALL_LIMIT else "")
                            + ("；失败示例：" + "；".join(f"0x{a:X} {why}" for a, why in failures[:2])
                               if failures else "")
                            + ("；无法换算：" + "、".join(invalid[:2]) if invalid else "")
                            + "。若游戏数值仍变回去，请勾选「锁定」")

    def _verify_write(self, addr: int, typ: str, key: str, expected):
        if not self.session or not self.session.alive():
            return
        vals = self.session.read_values_mixed([addr], {addr: typ})
        now = mem.transform_display(vals.get(addr), typ, key)
        if now is None:
            return
        if self._same_number(now, expected):
            self.status.setText(f"已回读确认：0x{addr:X} 保持 {mem.format_value(now, typ)}"
                                "（内存改动不写盘，退出游戏即失效）")
        else:
            self.revert_count += 1
            self.status.setText(f"数值被游戏改回了：目标 {mem.format_value(expected, typ)}，"
                                f"现在 {mem.format_value(now, typ)}。请勾选「锁定」持续写回，"
                                "或点「写入全部候选」覆盖其它副本")

    def _check_reverted(self):
        row = self.result_table.currentRow()
        if row < 0 or not self.result_table.item(row, 0):
            QMessageBox.information(self, "选择地址", "请先选中一行候选，再检查它是否被改回")
            return
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        addr = int(self.result_table.item(row, 0).data(Qt.UserRole))
        typ = self.result_types.get(addr, self.type_box.currentData())
        key = self.result_transforms.get(addr, "raw")
        vals = self.session.read_values_mixed([addr], {addr: typ})
        now = mem.transform_display(vals.get(addr), typ, key)
        old = mem.transform_display(self.baseline.get(addr), typ, key)
        if now is None:
            self.status.setText(f"0x{addr:X} 读取失败，可能地址已失效或进程已改变")
            return
        if self._same_number(now, old):
            self.status.setText(f"0x{addr:X} 当前 {mem.format_value(now, typ)}，"
                                "与上次一致，没有被改回")
        else:
            self.status.setText(f"0x{addr:X} 已从 {mem.format_value(old, typ)} 变成 "
                                f"{mem.format_value(now, typ)}：这是游戏逻辑在改写它。"
                                "重新写入后勾选「锁定」，或写入全部候选")

    def _on_freq_changed(self):
        ms = int(self.freq_box.currentData() or 100)
        self.freeze_timer.setInterval(ms)
        if self.freeze_timer.isActive():
            self.status.setText(f"写回频率已改为 {ms}ms · 已阻止 {self.revert_count} 次回写")

    def _on_freeze(self, state):
        if not bool(state):
            self.freeze_timer.stop()
            self.frozen.clear()
            self._fill_results()
            self.status.setText(f"锁定已停止（期间阻止了 {self.revert_count} 次回写）")
            return
        if self.frozen:
            ms = int(self.freq_box.currentData() or 100)
            self.freeze_timer.start()
            self.status.setText(f"已锁定 {len(self.frozen)} 个地址，每 {ms}ms 写回一次")
        else:
            self.status.setText("锁定已开启：写入新值后会自动持续写回，防止游戏把数值改回去")

    def _freeze_tick(self):
        if not self.session or not self.session.alive():
            self.freeze_timer.stop()
            self.frozen.clear()
            self.status.setText("进程已退出，锁定自动停止")
            return
        if not self.frozen:
            self.freeze_timer.stop()
            return
        typ_map = {a: self.result_types.get(a, self.type_box.currentData()) for a in self.frozen}
        vals = self.session.read_values_mixed(list(self.frozen), typ_map)
        dropped: list[tuple[int, str]] = []
        for addr, expected in list(self.frozen.items()):
            typ = typ_map[addr]
            key = self.result_transforms.get(addr, "raw")
            now = mem.transform_display(vals.get(addr), typ, key)
            if now is not None and not self._same_number(now, expected):
                self.revert_count += 1
            ok, detail = self.session.write_value_ex(addr, typ, expected, key)
            if not ok:
                dropped.append((addr, detail))
        if dropped:
            for addr, _ in dropped:
                self.frozen.pop(addr, None)
            self._fill_results()
        ms = int(self.freq_box.currentData() or 100)
        self.status.setText(f"已锁定 {len(self.frozen)} 个地址 · {ms}ms 写回 · "
                            f"已阻止 {self.revert_count} 次游戏回写"
                            + (f" · 已移除失效地址：{dropped[0][0]:#x}" if dropped else ""))

    # ------------------------------------------------------------ pointer / debug
    def _open_pointer(self):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        row = self.result_table.currentRow()
        target = 0
        if row >= 0 and self.result_table.item(row, 0):
            target = int(self.result_table.item(row, 0).data(Qt.UserRole))
        elif self.addresses:
            target = self.addresses[0]
        dlg = PointerDialog(self, self.pid, self.pname, target,
                            bool(self.cfg.get("dark", False)), self._use_pointer_chain)
        dlg.exec()

    def _add_address(self, addr: int, typ: str = "int32", key: str = "raw") -> int | None:
        if not self.session:
            return None
        if addr not in self.addresses:
            self.addresses.append(addr)
        self.result_types[addr] = typ
        self.result_transforms[addr] = key
        values = self.session.read_values_mixed([addr], {addr: typ})
        self.baseline[addr] = values.get(addr)
        self.count_tag.setText(f"{len(self.addresses):,} 个候选 · 第 {self.scan_round} 轮")
        self._fill_results()
        for row in range(self.result_table.rowCount()):
            it = self.result_table.item(row, 0)
            if it and int(it.data(Qt.UserRole)) == addr:
                return row
        return None

    def _use_pointer_chain(self, chain):
        row = self._add_address(chain.target)
        if row is None:
            QMessageBox.information(self, "无法加入候选", "目标地址暂时不可读，请重新扫描")
            return

        def open_editor():
            self.result_table.setCurrentCell(row, 0)
            self._edit_row(self.result_table.model().index(row, 0))

        QTimer.singleShot(0, open_editor)

    def _attach_debug(self):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        if self.pid == os.getpid():
            QMessageBox.information(self, "不能调试自身", "请选择游戏进程")
            return
        allowed, blocks, _ = mem.check_process(self.pid, self.pname)
        if not allowed:
            QMessageBox.warning(self, "已按合规边界拒绝", "该进程含受保护组件：\n · " +
                                "\n · ".join(blocks[:4]))
            return
        self._close_debug()
        try:
            session = dbg_mod.DebugSession(self.pid, self.pname)
            msg = session.open()
        except Exception as e:
            QMessageBox.warning(self, "附加失败", str(e))
            return
        self.dbg = session
        self.dbg_timer.start()
        self.dbg_attach.setEnabled(False)
        self.dbg_detach.setEnabled(True)
        self.dbg_watch.setEnabled(True)
        self.dbg_clear.setEnabled(True)
        self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def _set_debug_bp(self):
        if not self.dbg:
            return
        text = self.dbg_addr.text().strip()
        if not text:
            row = self.result_table.currentRow()
            if row < 0 or not self.result_table.item(row, 0):
                QMessageBox.information(self, "需要地址", "请选中一行候选，或在输入框里填地址")
                return
            text = f"0x{int(self.result_table.item(row, 0).data(Qt.UserRole)):X}"
            self.dbg_addr.setText(text)
        try:
            addr = int(text, 0)
        except ValueError:
            QMessageBox.warning(self, "地址不合法", "请用 0x 开头的十六进制地址")
            return
        msg = self.dbg.set_breakpoint(addr, int(self.dbg_size.currentData()),
                                      self.dbg_trigger.currentData())
        self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] 断点 0x{addr:X}：{msg}")

    def _clear_debug_bp(self):
        if self.dbg:
            self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] " +
                                self.dbg.clear_breakpoint())

    def _poll_debug(self):
        if not self.dbg:
            return
        for kind, payload in self.dbg.poll_events():
            if kind == "hit":
                tid, addr = payload
                self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] "
                                    f"线程 {tid:X} 改写了 0x{addr:X}（断点已自动解除）")
            elif kind == "exit":
                self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] 目标进程已退出")
                self._close_debug()
            elif kind == "error":
                self.dbg_log.append(f"[{time.strftime('%H:%M:%S')}] {payload}")

    def _close_debug(self):
        self.dbg_timer.stop()
        if self.dbg:
            try:
                self.dbg.close()
            except Exception:
                pass
            self.dbg = None
        self.dbg_attach.setEnabled(True)
        self.dbg_detach.setEnabled(False)
        self.dbg_watch.setEnabled(False)
        self.dbg_clear.setEnabled(False)

    # ------------------------------------------------------------ speed
    def _close_speed(self):
        if self.speed_ctl:
            try:
                self.speed_ctl.close()
            except Exception:
                pass
            self.speed_ctl = None

    def _apply_speed(self, force: float | None = None):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        if self.pid == os.getpid():
            QMessageBox.information(self, "不能调节自身", "HG 不能改变自己的运行速度，请选择游戏进程")
            return
        allowed, blocks, _ = mem.check_process(self.pid, self.pname)
        if not allowed:
            QMessageBox.warning(self, "已按合规边界拒绝", "该进程含受保护组件：\n · " +
                                "\n · ".join(blocks[:4]))
            return
        if not self.speed_ctl or self.speed_ctl.pid != self.pid:
            try:
                self.speed_ctl = speed_mod.SpeedController(self.pid, self.pname)
            except Exception as e:
                QMessageBox.warning(self, "附加失败", str(e))
                return
        factor = float(force) if force is not None else float(self.speed_box.value())
        strategy = self.speed_strategy.currentData() or "auto"
        try:
            msg = self.speed_ctl.set_speed(factor, strategy)
        except Exception as e:
            QMessageBox.warning(self, "速度调节失败", str(e))
            return
        self.speed_status.setText(msg)

    def _probe_speed(self):
        if not self.session or not self.session.alive():
            QMessageBox.information(self, "进程已退出", "请重新选择游戏进程")
            return
        data = speed_mod.probe_apis(self.pid, self.pname)
        if data.get("error"):
            self.speed_status.setText("探测失败：" + data["error"])
            return
        names = {"Sleep": "Sleep", "GetTickCount64": "GetTickCount64",
                 "GetTickCount": "GetTickCount", "timeGetTime": "timeGetTime",
                 "QueryPerformanceCounter": "QPC"}
        parts = [f"{names.get(k, k)} {v} 处" for k, v in data["slots"].items() if v]
        usable = "、".join(parts) if parts else "未发现导入表计时槽"
        loaded = ", ".join(data["loaded"]) if data["loaded"] else "无常见计时模块"
        self.speed_status.setText(
            f"只读探测：已加载 {loaded}；可接管 {usable}。"
            "若列表为空，先恢复正常再试「仅跳过 Sleep 入口」或「线程节流」方案。")

    # ------------------------------------------------------------ theme
    def refresh_theme(self):
        c = palette()
        self.refresh_btn.setIcon(icon("refresh", c["text_soft"], 18))
        if not (self.session and self.pid):
            self.proc_icon.setPixmap(icon("app", c["primary"], 28, 1.6).pixmap(30, 30))
        for tbl in (self.result_table,):
            for i in range(tbl.rowCount()):
                bg = QColor(c["card"] if i % 2 == 0 else c["table_alt"])
                for j in range(tbl.columnCount()):
                    it = tbl.item(i, j)
                    if it:
                        it.setBackground(bg)
                it = tbl.item(i, 0)
                if it:
                    it.setForeground(QColor(c["primary_deep"]))
                it = tbl.item(i, 4)
                if it:
                    it.setForeground(QColor(c["green"] if it.text() == "已锁定" else c["text_soft"]))

    def cleanup(self):
        if self._running():
            if self.task:
                self.task.cancel()
            self.thread.quit()
            self.thread.wait(1500)
        self.freeze_timer.stop()
        self.live_timer.stop()
        self._close_debug()
        self._close_speed()
        if self.session:
            self.session.close()
            self.session = None


class QScrollAreaCompat(QWidget):
    """简单容器：内部放一个自适应内容的滚动区，避免小窗口下控件被挤扁。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QScrollArea
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QScrollArea.NoFrame)
        self._scroll.setObjectName("PageScroll")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._scroll)

    def setWidget(self, w):
        self._scroll.setWidget(w)
