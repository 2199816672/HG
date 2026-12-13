"""HG 主窗口：无边框圆角外壳、侧边导航、工作流编排。"""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, QSize, QThread, Signal, QPoint, QUrl, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap, QPainter, QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QDialog,
                               QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
                               QPushButton, QSizeGrip, QStackedWidget, QVBoxLayout,
                               QWidget, QMessageBox)

from .. import updater
from ..version import APP_VERSION
from ..core import config
from ..core.models import CapabilityReport, ParsedFile
from ..core.scanner import ParseWorker, ScanWorker
from ..core.safety import DISCLAIMER
from .icons import icon
from .theme import build_qss, palette
from .widgets.common import (NoWheelComboBox, Toast, button, icon_button,
                             label, tag)
from .pages.home import HomePage
from .pages.scan import ScanPage
from .pages.editor import EditorPage
from .pages.backups import BackupsPage
from .pages.settings import SettingsPage
from .pages.memory import MemoryPage
from .pages.rpg import RpgPage
from .update_dialog import UpdateDialog, DownloadDialog, LATER, OPEN_PAGE, UPGRADE
from .update_workers import CheckWorker, DownloadWorker

RES = os.path.join(os.path.dirname(os.path.dirname(__file__)), "resources")
NAV = [("home", "开始", "home"), ("scan", "能力报告", "scan"),
       ("editor", "数据编辑", "edit"), ("rpg", "RPG 编辑", "sparkle"),
       ("memory", "内存修改", "zap"), ("backups", "备份还原", "backup"),
       ("settings", "设置关于", "settings")]


class DisclaimerDialog(QDialog):
    def __init__(self, parent=None, dark=False):
        super().__init__(parent)
        c = palette(dark)
        self.setWindowTitle("HG · 使用声明")
        self.setFixedSize(540, 430)
        self.setStyleSheet(f"QDialog {{ background: {c['root']}; border: 1px solid {c['border']};"
                           f" border-radius: 14px; }} QLabel {{ color: {c['text']}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 22, 26, 20)
        v.setSpacing(12)
        h = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(QPixmap(os.path.join(RES, "logo_128.png")).scaled(
            44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        h.addWidget(ic)
        t = QLabel("欢迎使用 HG")
        t.setStyleSheet(f"font-size: 20px; font-weight: 600; color: {c['text']};")
        h.addWidget(t, 1)
        h.addWidget(tag("仅供学习使用", "purple"))
        v.addLayout(h)
        body = QLabel(DISCLAIMER)
        body.setWordWrap(True)
        body.setStyleSheet(f"background: {c['card']}; border: 1px solid {c['border']};"
                           f" border-radius: 10px; padding: 14px;"
                           f" color: {c['text_soft']}; font-size: 12.5px; line-height: 1.7;")
        v.addWidget(body, 1)
        self.agree = QCheckBox("我已阅读并理解以上声明，同意仅在合法合规的本地场景使用")
        self.agree.setStyleSheet(f"color: {c['text']};")
        v.addWidget(self.agree)
        row = QHBoxLayout()
        row.addStretch()
        quit_b = button("退出")
        quit_b.clicked.connect(self.reject)
        self.ok = button("开始使用", "chevron", "primary")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.accept)
        self.agree.stateChanged.connect(lambda s: self.ok.setEnabled(bool(s)))
        row.addWidget(quit_b)
        row.addWidget(self.ok)
        v.addLayout(row)


class TitleBar(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.setObjectName("TitleBar")
        self.setFixedHeight(58)
        self.win = win
        self._drag = None
        h = QHBoxLayout(self)
        h.setContentsMargins(16, 0, 12, 0)
        h.setSpacing(10)
        self.logo = QLabel()
        self.logo.setFixedSize(34, 34)
        h.addWidget(self.logo)
        name = label("HG", "logo")
        h.addWidget(name)
        h.addSpacing(4)
        self.sub = label("护肝，慢慢玩", "muted")
        h.addWidget(self.sub)
        h.addStretch(1)
        self.theme_btn = icon_button("moon", "切换深色 / 浅色")
        self.theme_btn.clicked.connect(win.toggle_theme)
        h.addWidget(self.theme_btn)
        h.addSpacing(6)
        self.min_btn = icon_button("minimize", "最小化")
        self.min_btn.clicked.connect(win.showMinimized)
        h.addWidget(self.min_btn)
        self.max_btn = icon_button("maximize", "最大化 / 还原（也可双击标题栏）")
        self.max_btn.clicked.connect(win.toggle_maximize)
        h.addWidget(self.max_btn)
        self.close_btn = icon_button("close", "关闭")
        self.close_btn.clicked.connect(win.close)
        h.addWidget(self.close_btn)
        self.refresh_logo()

    def refresh_logo(self):
        pm = QPixmap(os.path.join(RES, "logo_128.png")).scaled(
            34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.logo.setPixmap(pm)
        self.theme_btn.setIcon(icon("sun" if self.win.cfg.get("dark") else "moon",
                                    palette(self.win.cfg.get("dark", False))["text_soft"], 18))
        self.max_btn.setIcon(icon("maximize", palette(self.win.cfg.get("dark", False))["text_soft"], 18))

    def mousePressEvent(self, e):
        child = self.childAt(e.position().toPoint())
        if e.button() == Qt.LeftButton and not isinstance(child, QPushButton):
            self._drag = e.globalPosition().toPoint() - self.win.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons() & Qt.LeftButton:
            self.win.move(e.globalPosition().toPoint() - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        if self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.cfg = config.load()
        self.setWindowTitle("HG · 护肝，慢慢玩")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowSystemMenuHint |
                            Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        # 按可用屏幕自适应，避免无边框窗口在小屏上超出可视区
        ag = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1240, max(900, ag.width() - 60)),
                    min(860, max(580, ag.height() - 60)))
        # 自由调节大小：更低的最小尺寸 + 右下角拖拽手柄 + 标题栏最大化按钮
        self.setMinimumSize(900, 580)
        self.setWindowIcon(QIcon(os.path.join(RES, "icon.ico")))
        QApplication.instance()._hg_dark = bool(self.cfg.get("dark", False))
        self.setStyleSheet(build_qss(self.cfg.get("dark", False)))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)
        self.root = QWidget()
        self.root.setObjectName("RootCard")
        outer.addWidget(self.root)
        eff = QGraphicsDropShadowEffect(self.root)
        eff.setBlurRadius(30)
        eff.setOffset(0, 6)
        eff.setColor(QColor(palette(self.cfg.get("dark", False))["shadow"]))
        self.root.setGraphicsEffect(eff)

        rv = QVBoxLayout(self.root)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        self.title = TitleBar(self)
        rv.addWidget(self.title)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.side = QWidget()
        self.side.setObjectName("SideBar")
        self.side.setFixedWidth(196)
        sv = QVBoxLayout(self.side)
        sv.setContentsMargins(12, 18, 12, 14)
        sv.setSpacing(6)
        cap = label("工作区", "muted")
        cap.setContentsMargins(10, 0, 0, 6)
        sv.addWidget(cap)
        self.nav_buttons: dict[str, QPushButton] = {}
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for key, text, ico in NAV:
            b = QPushButton(text)
            b.setProperty("nav", "true")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(icon(ico, palette(self.cfg.get("dark", False))["text_soft"], 18))
            b.setIconSize(QSize(18, 18))
            b.clicked.connect(lambda _, k=key: self.goto(k))
            self.nav_group.addButton(b)
            sv.addWidget(b)
            self.nav_buttons[key] = b
        sv.addStretch(1)
        self.side_badge = QWidget()
        self.side_badge.setProperty("badge", "true")
        bl = QVBoxLayout(self.side_badge)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(5)
        t = QLabel("仅供学习使用")
        t.setProperty("tone", "badge_text")
        bl.addWidget(t)
        d = QLabel("本地单机 · 不碰 DRM\n与反作弊")
        d.setProperty("tone", "muted_tiny")
        bl.addWidget(d)
        sv.addWidget(self.side_badge)
        ver = label(f"HG v{APP_VERSION}", "muted")
        ver.setAlignment(Qt.AlignCenter)
        sv.addWidget(ver)
        body.addWidget(self.side)

        self.content = QWidget()
        self.content.setObjectName("ContentArea")
        cv = QVBoxLayout(self.content)
        cv.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        cv.addWidget(self.stack)
        body.addWidget(self.content, 1)
        rv.addLayout(body, 1)

        grip = QSizeGrip(self.root)
        rv.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)

        self.toast = Toast(self.root)
        self.report: CapabilityReport | None = None
        self.parsed: list[ParsedFile] = []
        self.thread: QThread | None = None
        self.worker = None
        self._drafts_backup: dict = {}
        self._build_pages()
        self.goto("home")
        self._update_busy = False
        self._update_silent = False
        if not self.cfg.get("disclaimer_accepted", False):
            QTimer.singleShot(120, self._show_disclaimer)
        if self.cfg.get("auto_check_update", True):
            QTimer.singleShot(2200, lambda: self.check_update(silent=True))

    # ------------------------------------------------------------ pages
    def _build_pages(self):
        self.pages = {}
        hp = HomePage(self.cfg)
        hp.dropped.connect(self.start_target)
        self.pages["home"] = hp
        sp = ScanPage()
        sp.rescan.connect(self._rescan)
        sp.cancel.connect(self.cancel_work)
        sp.goto.connect(self.goto)
        self.pages["scan"] = sp
        ep = EditorPage(self.cfg)
        ep.applied.connect(self._on_applied)
        ep.goto.connect(self.goto)
        ep.reparse.connect(self._reparse)
        self.pages["editor"] = ep
        mp = MemoryPage(self.cfg)
        self.pages["memory"] = mp
        rp = RpgPage(self.cfg)
        self.pages["rpg"] = rp
        bp = BackupsPage(self.cfg)
        bp.changed.connect(lambda: self.toast.show_msg("备份已更新", "ok"))
        self.pages["backups"] = bp
        st = SettingsPage(self.cfg)
        st.theme_changed.connect(self.set_theme)
        st.changed.connect(lambda: None)
        st.check_update_requested.connect(lambda: self.check_update(False))
        self.pages["settings"] = st
        for p in self.pages.values():
            self.stack.addWidget(p)

    def goto(self, key: str):
        if key not in self.pages:
            return
        self.stack.setCurrentWidget(self.pages[key])
        self.nav_buttons[key].setChecked(True)
        b = self.nav_buttons[key]
        b.setProperty("nav", "false")
        b.setProperty("navactive", "true")
        for k, other in self.nav_buttons.items():
            if k != key:
                other.setProperty("nav", "true")
                other.setProperty("navactive", "false")
        for w in (b, *self.nav_buttons.values()):
            w.style().polish(w)
        if key == "backups":
            self.pages["backups"].refresh()
        if key == "home":
            self.pages["home"].refresh()
        if key == "memory":
            self.pages["memory"].on_show()
        if key == "rpg":
            self.pages["rpg"].set_report(self.report)

    # ------------------------------------------------------------ theme
    def set_theme(self, dark: bool):
        """纯样式刷新：不销毁任何控件，工作状态完整保留。"""
        self.cfg["dark"] = bool(dark)
        config.save(self.cfg)
        QApplication.instance()._hg_dark = bool(dark)
        self.setStyleSheet(build_qss(bool(dark)))
        c = palette(bool(dark))
        eff = self.root.graphicsEffect()
        if isinstance(eff, QGraphicsDropShadowEffect):
            eff.setColor(QColor(c["shadow"]))
        self.title.refresh_logo()
        for key, text, ico in NAV:
            self.nav_buttons[key].setIcon(icon(ico, c["text_soft"], 18))
        for p in self.pages.values():
            fn = getattr(p, "refresh_theme", None)
            if fn:
                fn()
            for combo in p.findChildren(NoWheelComboBox):
                combo.refresh_theme()
            p.style().polish(p)
        for combo in self.findChildren(NoWheelComboBox):
            combo.refresh_theme()
        self.style().polish(self)
        self.toast.show_msg("已切换" + ("深色" if dark else "浅色") + "主题", "ok")

    def toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def toggle_theme(self):
        self.set_theme(not self.cfg.get("dark", False))
        st = self.pages["settings"]
        st.dark.setChecked(bool(self.cfg.get("dark")))

    # ------------------------------------------------------------ workflow
    def _show_disclaimer(self):
        d = DisclaimerDialog(self, self.cfg.get("dark", False))
        if d.exec() == QDialog.Accepted:
            self.cfg["disclaimer_accepted"] = True
            config.save(self.cfg)
            self.toast.show_msg("欢迎使用 HG · 拖入一个游戏开始", "ok")
        else:
            self.close()

    def start_target(self, target: str):
        if not target or not os.path.exists(target):
            self.toast.show_msg("路径不存在，请重新选择", "err")
            return
        self.cfg = config.add_recent(self.cfg, target)
        config.save(self.cfg)
        self._target = target
        self.goto("scan")
        self._run_scan(target)

    def _rescan(self):
        if getattr(self, "_target", ""):
            self._run_scan(self._target)

    def _run_scan(self, target: str):
        self.cancel_work()
        self.report = None
        self.parsed = []
        self.pages["editor"].load([], None)
        self.pages["scan"].show_scanning(target)
        self._start_worker(ScanWorker(
            target, self.cfg.get("scan_save_locations", True),
            exclude_dirs=[self.cfg.get("backup_dir", ""), self.cfg.get("recipes_dir", "")]),
            self._on_scan_done)

    def _on_scan_done(self, report: CapabilityReport):
        self.report = report
        self.pages["scan"].set_report(report)
        if report.exe:
            self.pages["memory"].set_hint(report.exe)
        if report.blocked:
            self.toast.show_msg("检测到受保护组件，已按合规边界拒绝处理", "warn")
            return
        if not report.candidates:
            self.toast.show_msg("没有找到可自动处理的数据文件，请查看报告里的手工路径", "warn")
            self.pages["editor"].load([], report)
            return
        cands = report.candidates[:int(self.cfg.get("max_candidates", 240))]
        self._start_worker(ParseWorker(cands, self.cfg.get("recipes_dir", ""), self.report),
                           self._on_parse_done)
        self.pages["scan"].set_progress(100, f"正在解析 {len(cands)} 个数据文件…")

    def _on_parse_done(self, parsed: list[ParsedFile]):
        self.parsed = parsed
        self.pages["scan"].update_insight(self.report)
        self.pages["editor"].load(parsed, self.report)
        good = len([p for p in parsed if p.fields])
        self.toast.show_msg(f"就绪：{good} 个文件、{sum(len(p.fields) for p in parsed):,} 个字段已载入", "ok")
        self.pages["scan"].set_progress(100, "解析完成，可进入数据编辑")

    def _reparse(self):
        if self.report and self.report.candidates:
            self._start_worker(
                ParseWorker(self.report.candidates[:int(self.cfg.get("max_candidates", 240))],
                            self.cfg.get("recipes_dir", ""), self.report),
                self._on_parse_done)

    def _start_worker(self, worker, done_slot):
        self.cancel_work()
        self.thread = QThread()
        self.worker = worker
        worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run)
        worker.progress.connect(self.pages["scan"].set_progress)
        worker.finished.connect(done_slot)
        worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def cancel_work(self):
        if self.worker:
            try:
                self.worker.cancel()
            except Exception:
                pass
        if self.thread and self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(1200)
        self.thread = None
        self.worker = None

    def _on_applied(self, res):
        if res.ok:
            self.toast.show_msg(f"已应用 {res.verified} 项修改，写入前已备份、写入后已回读校验", "ok")
            self.pages["backups"].refresh()
            self._reparse()   # 刷新解析缓存，避免后续写入覆盖本次改动
        else:
            detail = "；".join(res.errors[:2]) if res.errors else "未知原因"
            self.toast.show_msg(f"写入未完成：{detail}" + ("（已自动还原）" if res.rolled_back else ""), "err")
        if res.warnings:
            print("[HG] warnings:", *res.warnings[:8], sep="\n  ")

    # ------------------------------------------------------------ update
    def _set_update_button(self, busy: bool):
        btn = getattr(self.pages.get("settings"), "check_update_btn", None)
        if btn:
            btn.setEnabled(not busy)
            btn.setText("检测中..." if busy else "检查更新")

    def check_update(self, silent: bool = False):
        if getattr(self, "_update_busy", False):
            return
        self._update_busy = True
        self._update_silent = silent
        self._set_update_button(True)
        self._up_worker = CheckWorker()
        self._up_thread = QThread()
        self._up_worker.moveToThread(self._up_thread)
        self._up_thread.started.connect(self._up_worker.run)
        self._up_worker.finished.connect(self._on_update_info)
        self._up_worker.failed.connect(self._on_update_error)
        self._up_thread.finished.connect(self._up_thread.deleteLater)
        self._up_thread.start()

    def _stop_update_thread(self):
        thread = getattr(self, "_up_thread", None)
        if thread and thread.isRunning():
            thread.quit()

    def _on_update_error(self, message: str):
        self._update_busy = False
        self._set_update_button(False)
        self._stop_update_thread()
        if not self._update_silent:
            QMessageBox.warning(self, "检测更新失败", message)

    def _on_update_info(self, info):
        self._update_busy = False
        self._set_update_button(False)
        self._stop_update_thread()
        if not updater.is_newer(info.version, APP_VERSION):
            if not self._update_silent:
                QMessageBox.information(self, "已是最新版本",
                                        f"当前 v{APP_VERSION} 已是最新版本。")
            return
        dlg = UpdateDialog(info, self)
        result = dlg.exec()
        if result == OPEN_PAGE:
            QDesktopServices.openUrl(QUrl(info.page_url))
        elif result == UPGRADE:
            self._download_update(info)

    def _download_update(self, info):
        dlg = DownloadDialog(info, self)
        cancel = dlg.cancel
        worker = DownloadWorker(info, cancel)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(dlg.set_progress)
        worker.done.connect(dlg.set_done)
        worker.failed.connect(dlg.set_failed)
        thread.finished.connect(thread.deleteLater)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        self._dl_worker, self._dl_thread = worker, thread
        thread.start()
        result = dlg.exec()
        if result == UPGRADE and dlg._result:
            updater.queue_install(dlg._result)
            self.close()
        else:
            cancel.set()
        if thread.isRunning():
            thread.quit()
            thread.wait(800)

    # ------------------------------------------------------------ window
    def closeEvent(self, e):
        self.cancel_work()
        self.pages["memory"].cleanup()
        config.save(self.cfg)
        e.accept()
