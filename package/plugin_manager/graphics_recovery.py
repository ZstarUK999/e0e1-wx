"""绘图环境（WebGL 上下文）丢失检测，Windows 与 Mac 微信共用。

丢失后游戏逻辑照常运行、调试通道也正常，只是画面全黑，而且 Cocos 不会自己恢复，只能重启游戏。
这里只读游戏自身的状态，不截图、不要求窗口在前台。游戏卡死、纯白屏仍归 blank_recovery.py（仅 Windows）。
"""
from __future__ import annotations

import logging
import time

LOG = logging.getLogger('plugin_manager')
CHECK_SECONDS = 5
CONFIRM_SAMPLES = 3
COOLDOWN_SECONDS = 300

# true=已丢失，false=正常，null=引擎还没就绪，无法判断。
LOST_EXPRESSION = """(()=>{const g=globalThis,c=g.cc||g.GameGlobal&&g.GameGlobal.cc;
const d=c&&c.director&&c.director.root&&c.director.root.device,gl=d&&d.gl;
return gl&&typeof gl.isContextLost==='function'?gl.isContextLost():null;})()"""

# 先应答再重启：重启会立刻断开调试通道。
RESTART_EXPRESSION = """(()=>{const g=globalThis,w=g.wx||g.GameGlobal&&g.GameGlobal.wx;
if(!w||typeof w.restartMiniProgram!=='function')return false;
setTimeout(()=>w.restartMiniProgram({path:''}),100);return true;})()"""


class GraphicsRecovery:
    confirm_samples = CONFIRM_SAMPLES
    found_message = '检测到游戏绘图环境丢失（画面全黑），正在确认'

    def __init__(self, check, restart, *, clock=time.monotonic):
        self.check, self.restart, self.clock = check, restart, clock
        self.session = None
        self.failed_session = None   # 这个会话已经重启失败过，不再反复尝试
        self.samples = 0
        self.next_check = 0
        self.restarting = False

    @property
    def active(self):
        """正在确认或重启；此时截图恢复要让路，避免两套同时重开。"""
        return self.restarting or self.samples > 0

    def due(self):
        return not self.restarting and self.clock() >= self.next_check

    def reset(self):
        if not self.restarting:
            self.samples = 0

    async def poll(self, session, *, kicked=False, closing=False):
        if self.restarting:
            return
        if closing or kicked or not session or session == self.failed_session:
            self.samples = 0
            return
        if session != self.session:
            self.session, self.samples = session, 0
        self.next_check = self.clock() + CHECK_SECONDS
        try:
            lost = await self.check()
        except Exception:
            self.samples = 0
            raise
        if lost is not True:
            self.samples = 0
            return
        self.samples += 1
        if self.samples == 1:
            LOG.info(self.found_message)
        if self.samples < self.confirm_samples:
            return
        self.restarting = True
        try:
            if not await self.restart():
                self.failed_session = session
        except Exception:
            self.failed_session = session
            raise
        finally:
            self.samples = 0
            self.next_check = self.clock() + COOLDOWN_SECONDS
            self.restarting = False
