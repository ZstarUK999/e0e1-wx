"""游戏与服务器断线且重连失败后的恢复检测（微信）。

断线约 30 秒后游戏放弃重连，弹出“您已断开连接，是否重新登录游戏？”等人点击；此时调试通道仍正常，
但所有请求都会立刻失败。只认“连接超时”这一种断线：顶号、被踢、停服都不处理，以免把玩家在别处的登录顶下去。
"""
from __future__ import annotations

from .graphics_recovery import GraphicsRecovery

# true=已断线且服务器可以访问，false=连接正常或游戏自己还在重连，null=无法判断或网络还没恢复。
DISCONNECTED_EXPRESSION = """(async()=>{const g=globalThis;
if(!g.ROLE||!g.ROLE.id||!g.System)return null;
const {NetworkManager}=await g.System.import('chunks:///_virtual/network-manager.ts');
const n=NetworkManager&&NetworkManager.ins,ws=n&&n.wsDelegate;
if(!ws||!ws.socket||typeof n.isAlive!=='function'||typeof n.onClose!=='function')return null;
let s=g.__e0e1Connection;
if(!s||s.owner!==n){s=g.__e0e1Connection={owner:n,code:null};
n.onClose(e=>{const d=e&&e.data;s.code=d&&typeof d.code==='number'?d.code:null;},s);}
if(n.isAlive()){s.code=null;return false;}
if(s.code!==-2)return null;
const w=g.wx||g.GameGlobal&&g.GameGlobal.wx,url=String(ws.socket._url||'').replace(/^ws/,'http').replace(/\\/agent.*$/,'/');
if(!w||typeof w.request!=='function'||!/^https?:/.test(url))return null;
return await new Promise(done=>w.request({url,timeout:4000,success:()=>done(true),fail:()=>done(null)}));})()"""


class ConnectionRecovery(GraphicsRecovery):
    confirm_samples = 6   # 每 5 秒一次，网络连续可用约半分钟才重启，避开反复闪断。
    found_message = '游戏已与服务器断线，重连失败；网络可用，正在确认是否需要重启游戏'
