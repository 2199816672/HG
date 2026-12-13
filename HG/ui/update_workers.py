"""更新检测 / 下载的后台线程对象（网络不占 UI 线程）。"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Slot

from .. import updater


class CheckWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    @Slot()
    def run(self):
        try:
            self.finished.emit(updater.fetch_latest_release())
        except Exception as exc:
            self.failed.emit(str(exc))


class DownloadWorker(QObject):
    progress = Signal(int, int)
    done = Signal(str, bool)   # path, verified(None 用 False 表示跳过校验)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, info, cancel: threading.Event | None = None):
        super().__init__()
        self.info = info
        self.cancel = cancel or threading.Event()

    @Slot()
    def run(self):
        try:
            dest = updater.safe_download_path(self.info)
            path = updater.download_file(
                updater.installer_url(self.info), dest,
                progress_cb=lambda d, t: self.progress.emit(int(d), int(t)),
                cancel=self.cancel, expected_size=self.info.setup_size,
                headers=updater.download_headers())
            verified = updater.verify_download(path, self.info.sha256)
            self.done.emit(str(path), verified is True)
        except updater.UpdateCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(updater.friendly_network_error(exc))
