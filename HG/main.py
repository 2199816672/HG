"""HG 应用入口。"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

RES = os.path.join(os.path.dirname(__file__), "resources")


def main():
    if hasattr(Qt, "AA_UseHighDpiPixmaps"):
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("HG")
    app.setApplicationDisplayName("HG · 护肝，慢慢玩")
    app.setOrganizationName("HG")
    f = QFont("Microsoft YaHei UI", 9)
    f.setHintingPreference(QFont.PreferDefaultHinting)
    app.setFont(f)
    ico = os.path.join(RES, "icon.ico")
    if os.path.isfile(ico):
        app.setWindowIcon(QIcon(ico))
    from .ui.main_window import MainWindow
    win = MainWindow()
    win.show()
    app.exec()
    # 主窗口退出后才能启动安装程序，否则 Inno Setup 的 CloseApplications
    # 会和仍在运行的 HG.exe 抢文件。
    from .updater import consume_pending_install, launch_installer
    pending = consume_pending_install()
    if pending:
        try:
            launch_installer(pending)
        except Exception as exc:
            print("[HG] 启动安装程序失败:", exc)
    sys.exit(0)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    main()
