"""日常无人值守时暂停，给系统通知；发不出通知不影响主流程。"""
from __future__ import annotations

import logging
import os
import subprocess
import sys

LOG = logging.getLogger('plugin_manager')
_tray = None


def notify(title: str, text: str) -> None:
    if os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
        return
    try:
        if sys.platform == 'darwin':
            # 文字走参数传入，不拼进脚本。
            subprocess.Popen(['/usr/bin/osascript', '-e', 'on run argv',
                              '-e', 'display notification (item 2 of argv) with title (item 1 of argv) sound name "Ping"',
                              '-e', 'end run', title, text],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        global _tray
        from PySide6.QtWidgets import QApplication, QStyle, QSystemTrayIcon
        app = QApplication.instance()
        if app is None:
            return
        if _tray is None:
            _tray = QSystemTrayIcon(app.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning), app)
        _tray.show()
        _tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Warning, 15000)
    except Exception as exc:
        LOG.warning('系统通知发送失败：%s', exc)
