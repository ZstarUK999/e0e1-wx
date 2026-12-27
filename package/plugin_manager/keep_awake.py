"""托管时防熄屏（仅 macOS，仅接电源）。

Mac 微信收到锁屏或系统睡眠通知就会关掉小程序窗口，托管随之中断。这里用系统自带的 caffeinate
阻止无操作熄屏和睡眠；手动锁屏、合盖拦不住。用电池时不阻止，避免耗光电量。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time

import psutil

LOG = logging.getLogger('plugin_manager')
CHECK_SECONDS = 5


def on_ac_power():
    """接着电源才返回 True；没有电池的台式机视为接电源，读不到状态按电池处理。"""
    try:
        battery = psutil.sensors_battery()
    except Exception:
        return False
    return battery is None or battery.power_plugged is True


def _caffeinate():
    # -w：插件异常退出时 caffeinate 随之结束，不会让屏幕一直亮着。
    return subprocess.Popen(['/usr/bin/caffeinate', '-di', '-w', str(os.getpid())],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class KeepAwake:
    def __init__(self, *, supported=None, on_ac=on_ac_power, spawn=_caffeinate, clock=time.monotonic):
        self.supported = sys.platform == 'darwin' if supported is None else supported
        self.on_ac, self.spawn, self.clock = on_ac, spawn, clock
        self.process = None
        self._next_check = 0.0
        self._notice = None

    @property
    def active(self):
        return self.process is not None and self.process.poll() is None

    def update(self, wanted):
        """每次轮询调用；电源状态和 caffeinate 是否存活每 5 秒检查一次。"""
        if not self.supported:
            return
        if not wanted:
            self.release()
            return
        now = self.clock()
        if now < self._next_check:
            return
        self._next_check = now + CHECK_SECONDS
        if not self.on_ac():
            self._stop()
            self._log('battery', '正在使用电池，不阻止熄屏；锁屏后微信会关闭小程序')
            return
        if self.active:
            return
        try:
            self.process = self.spawn()
        except OSError as exc:
            self.process = None
            self._log('error', f'防熄屏启动失败：{exc}')
            return
        self._log('active', '已接电源，托管期间阻止自动熄屏')

    def release(self):
        """不再需要：立即放开，下次需要时马上重新检查。"""
        self._stop()
        self._next_check = 0.0
        if self._notice == 'active':
            LOG.info('防熄屏已解除')
        self._notice = None

    def _stop(self):
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()

    def _log(self, key, message):
        if key != self._notice:
            self._notice = key
            LOG.info(message)
