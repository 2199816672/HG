"""HG 更新提示与下载窗口。"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout,
                               QLabel, QProgressBar, QVBoxLayout)

from ..version import APP_VERSION
from .theme import build_qss, palette
from .widgets.common import button, hline

LATER = 0
OPEN_PAGE = 1
UPGRADE = 2


def _fmt_size(n: float) -> str:
    if n <= 0:
        return "0 MB"
    mb = n / 1024 / 1024
    return f"{mb:.1f} MB" if mb >= 0.1 else f"{n / 1024:.0f} KB"


def _note(body: str, limit: int = 180) -> str:
    lines = []
    for raw in str(body or "").splitlines():
        line = raw.strip().lstrip("-*# ").strip()
        if not line or line.startswith("```"):
            continue
        lines.append(line)
        if len(lines) >= 3:
            break
    text = "\n".join(lines)
    return text[:limit] + "…" if len(text) > limit else text


class _Base(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        c = palette()
        self.setMinimumWidth(480)
        self.setStyleSheet(build_qss(bool(getattr(QApplication.instance(), "_hg_dark", False))) + f"""
            QDialog {{ background: {c['root']}; }}
            QFrame#upCard {{ background: {c['card']}; border: 1px solid {c['border']};
                             border-radius: 12px; }}
            QLabel#upTitle {{ color: {c['text']}; font-size: 18px; font-weight: 700; }}
            QLabel#upText {{ color: {c['text_soft']}; font-size: 12.5px; }}
            QLabel#upMuted {{ color: {c['muted']}; font-size: 12px; }}
            QProgressBar {{ background: {c['card2']}; border: 1px solid {c['border']};
                            border-radius: 6px; height: 10px; }}
            QProgressBar::chunk {{ background: {c['primary']}; border-radius: 5px; }}
        """)

    def _card(self, layout: QVBoxLayout):
        card = QFrame()
        card.setObjectName("upCard")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(18, 16, 18, 16)
        inner.setSpacing(10)
        layout.addWidget(card)
        return inner


class UpdateDialog(_Base):
    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("发现新版本")
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(14)
        inner = self._card(v)
        t = QLabel(f"HG v{info.version} 已发布")
        t.setObjectName("upTitle")
        inner.addWidget(t)
        s = QLabel(f"当前版本 v{APP_VERSION}" +
                   (f" · 安装包 {_fmt_size(info.setup_size)}" if info.setup_size else ""))
        s.setObjectName("upMuted")
        inner.addWidget(s)
        body = _note(info.body)
        if body:
            b = QLabel(body)
            b.setObjectName("upText")
            b.setWordWrap(True)
            inner.addWidget(b)
        hint = QLabel("本地检测，不上传任何数据；升级会保留设置、备份与规则库。")
        hint.setObjectName("upMuted")
        hint.setWordWrap(True)
        inner.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(9)
        later = button("稍后")
        later.clicked.connect(lambda: self.done(LATER))
        row.addWidget(later)
        page = button("查看发布页")
        page.clicked.connect(lambda: self.done(OPEN_PAGE))
        row.addWidget(page)
        go = button("立即升级" if info.has_installer else "打开发布页",
                    "zap" if info.has_installer else "chevron", "primary")
        go.clicked.connect(lambda: self.done(UPGRADE if info.has_installer else OPEN_PAGE))
        row.addWidget(go, 1)
        v.addLayout(row)


class DownloadDialog(_Base):
    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("正在下载更新")
        self.cancel = threading.Event()
        self._result = None
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(14)
        inner = self._card(v)
        t = QLabel(info.setup_name)
        t.setObjectName("upTitle")
        inner.addWidget(t)
        self.status = QLabel("正在连接下载服务器……")
        self.status.setObjectName("upText")
        self.status.setWordWrap(True)
        inner.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        inner.addWidget(self.progress)
        self.detail = QLabel("准备中")
        self.detail.setObjectName("upMuted")
        inner.addWidget(self.detail)
        inner.addWidget(hline())
        tip = QLabel("下载完成后校验 SHA256；安装时程序会退出并由安装程序自动重启。")
        tip.setObjectName("upMuted")
        tip.setWordWrap(True)
        inner.addWidget(tip)

        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = button("取消下载")
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn)
        self.install_btn = button("暂不安装", "check", "primary")
        self.install_btn.setEnabled(False)
        self.install_btn.clicked.connect(self._install)
        row.addWidget(self.install_btn)
        v.addLayout(row)

    def set_progress(self, done: int, total: int):
        if total > 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(min(100, int(done * 100 / total)))
            self.detail.setText(f"{_fmt_size(done)} / {_fmt_size(total)}")
        else:
            self.detail.setText(f"已下载 {_fmt_size(done)}")

    def set_done(self, path: str, verified: bool):
        self._result = path
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.status.setText("下载完成，SHA256 校验通过" if verified
                            else "下载完成（发布页未提供校验值，已跳过校验）")
        self.detail.setText("点击「立即安装」继续")
        self.cancel_btn.setText("关闭")
        self.install_btn.setText("立即安装")
        self.install_btn.setEnabled(True)

    def set_failed(self, message: str):
        self.status.setText("下载失败：" + message)
        self.detail.setText("可关闭后重试，或到发布页手动下载")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.cancel_btn.setText("关闭")
        self.install_btn.setEnabled(False)

    def _install(self):
        if self._result:
            self.done(UPGRADE)
        else:
            self.reject()

    def reject(self):
        if not self._result:
            self.cancel.set()
        super().reject()
