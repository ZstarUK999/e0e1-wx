"""Douyin cache injection and a session-bound local filesystem transport.

The existing feature scripts/resident are reused. This is not a CDP endpoint.
Only the selected app's root game.js and our own mailbox files are changed.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import time
import uuid

import psutil
from PySide6.QtCore import QObject, QTimer, Signal

from .transport import PluginTransport, ContextDestroyed, CommandPending
from package.js_injection.runtime_toggle import (
    build_runtime_toggle_disable_expression, build_runtime_toggle_enable_expression,
)
from package.daily_tasks.scheduler import ExecutionUncertain, ListTimeoutError, RetryableTaskError, TaskDeferredError

APPID = 'tt310e47b3ae06acc002'
MARKER = b'/* e0e1-douyin-plugin-bridge-v1 */'
LOG = logging.getLogger('plugin_manager.douyin')
HIDDEN_STALL_MS = 60000
EXPIRED_MESSAGE = '命令已过期，未执行'
ANCHOR = re.compile(rb'(__tt_define__\("game\.js",\(function\([^)]*\)\{"use strict";)')


def sha(data):
    return hashlib.sha256(data).hexdigest()


# A platform read (the game polls its mailbox) or an antivirus scan can hold the
# destination open on Windows, which makes the rename fail with WinError 5.
# Slow machines have been seen holding it longer than 50ms, so back off for ~2s.
REPLACE_DELAYS = (.01, .02, .03, .05, .05, .1, .1, .15, .2, .25, .3, .4, .4)


def lock_holders(*paths):
    """Windows 重启管理器查出正在占用这些文件的进程，如「douyin.exe(1234)」「360tray.exe(88)」。

    只用于写文件失败后的诊断，查不到或非 Windows 时返回空列表，不抛异常。
    """
    if os.name != 'nt':
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class UniqueProcess(ctypes.Structure):
            _fields_ = [('pid', wintypes.DWORD), ('start', wintypes.FILETIME)]

        class ProcessInfo(ctypes.Structure):
            _fields_ = [('process', UniqueProcess), ('app', ctypes.c_wchar * 256),
                        ('service', ctypes.c_wchar * 64), ('type', ctypes.c_int),
                        ('status', wintypes.ULONG), ('session', wintypes.DWORD), ('restartable', wintypes.BOOL)]

        rm = ctypes.WinDLL('rstrtmgr')
        handle = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(handle), 0, key):
            return []
        try:
            names = [str(Path(p)) for p in paths if Path(p).exists()]
            if not names:
                return []
            files = (wintypes.LPCWSTR * len(names))(*names)
            if rm.RmRegisterResources(handle, len(names), files, 0, None, 0, None):
                return []
            needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD()
            result = rm.RmGetList(handle, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            if result not in (0, 234) or not needed.value:
                return []
            infos = (ProcessInfo * needed.value)()
            count = wintypes.UINT(needed.value)
            if rm.RmGetList(handle, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons)):
                return []
            holders = []
            for info in infos[:count.value]:
                pid = info.process.pid
                try:
                    name = psutil.Process(pid).name()
                except (psutil.Error, OSError):
                    name = info.app or '未知进程'
                holders.append(f'{name}({pid})')
            return holders
        finally:
            rm.RmEndSession(handle)
    except Exception:
        return []


def _replace_failed(path, temporary, waited_ms, attempts):
    LOG.error('写入抖音命令文件失败：%s，重试 %s 次共 %.0fms 仍被占用；占用进程=%s；目标存在=%s 只读=%s',
              path.name, attempts, waited_ms, lock_holders(path, temporary) or '未查到',
              path.exists(), path.exists() and not os.access(path, os.W_OK))


def _replace_slow(path, waited_ms, attempts):
    # 偶尔一次正常；频繁出现说明有程序（常见为杀毒软件）在扫描抖音缓存目录。
    if waited_ms >= 100:
        LOG.warning('抖音命令文件被占用，重试 %s 次共 %.0fms 后写入成功：%s', attempts, waited_ms, path.name)


def _prepare_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    return path, temporary


def atomic_json(path, data):
    path, temporary = _prepare_json(path, data)
    started = time.monotonic()
    for attempt, delay in enumerate((*REPLACE_DELAYS, None)):
        try:
            os.replace(temporary, path)
            if attempt:
                _replace_slow(path, (time.monotonic() - started) * 1000, attempt)
            return
        except PermissionError:
            if delay is None:
                _replace_failed(path, temporary, (time.monotonic() - started) * 1000, attempt)
                raise
            time.sleep(delay)


async def atomic_json_async(path, data):
    """Same as atomic_json, but waits without blocking the event loop."""
    path, temporary = _prepare_json(path, data)
    started = time.monotonic()
    for attempt, delay in enumerate((*REPLACE_DELAYS, None)):
        try:
            os.replace(temporary, path)
            if attempt:
                _replace_slow(path, (time.monotonic() - started) * 1000, attempt)
            return
        except PermissionError:
            if delay is None:
                _replace_failed(path, temporary, (time.monotonic() - started) * 1000, attempt)
                raise
            await asyncio.sleep(delay)


def douyin_ready():
    for process in psutil.process_iter(['name']):
        try:
            if str(process.info['name']).lower() == 'douyin.exe':
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return False


class DouyinCache:
    def __init__(self, settings_dir, cache_root=None):
        self.settings = Path(settings_dir) / 'douyin-bridge'
        self.root = Path(cache_root) if cache_root else Path(os.environ['APPDATA']) / 'douyin/microGameCache'
        self.user = self.root / APPID / 'user'
        self.settings.mkdir(parents=True, exist_ok=True)
        token_path = self.settings / 'token.json'
        if token_path.exists():
            self.token = json.loads(token_path.read_text(encoding='utf-8'))['token']
        else:
            self.token = secrets.token_hex(32)
            atomic_json(token_path, {'token': self.token})
        self.build = ''
        self.version = ''
        self._last_status = None
        self._diagnostic_key = None
        self._next_diagnostic = 0.0
        self._network_runtime = None
        self._network_seq = 0
        self._next_network_summary = 0.0
        self._network_error = ''
        self._network_clock = None
        self._loop_error = ''
        self._loop_frames = None

    def mailbox(self, name):
        return self.user / f'e0e1-plugin-{name}.json'

    def command_path(self, runtime, sequence):
        """每条命令单独一个文件，名字与 douyin_bridge.js 的 readCommand 一致。

        游戏每 100ms 读一次命令；固定文件名时，读取会占住目标，Windows 上改名就失败。
        """
        if not re.fullmatch(r'[A-Za-z0-9-]+', str(runtime)):
            raise ValueError('抖音会话标识无效')
        return self.mailbox(f'command-{runtime}-{int(sequence)}')

    def discard_command(self, runtime, sequence):
        try:
            self.command_path(runtime, sequence).unlink(missing_ok=True)
        except (OSError, ValueError, TypeError):
            pass    # 仍被占用就留着：游戏不会再读这个名字，下次启动时清理

    def clear_commands(self):
        for path in [*self.user.glob('e0e1-plugin-command-*'), *self.user.glob('e0e1-plugin-command.json*')]:
            try:
                path.unlink()
            except OSError:
                pass

    def compiled_source(self):
        # Embed original scripts as literal functions; never compile JS at runtime.
        manager = Path(__file__).resolve().parent
        package = manager.parent
        scripts = package.parent / 'tools/js'
        from .lazy_runtime import SOURCES, factory_source
        core=manager.joinpath('plugin_runtime.js').read_text(encoding='utf-8')
        factories='{'+','.join(name+':'+factory_source(name) for name in SOURCES)+'}'
        resident=core+'\nconst available='+factories+r'''
if(g.__e0e1PluginRuntime)return {resident_id:g.__e0e1PluginRuntime.id,capabilities:['lazy-v1']};
g.__e0e1PluginRuntime=createPluginRuntime(g,id,async(name,resident)=>{
  if(!available[name])throw Error('unknown lazy feature: '+name);
  return available[name](g,resident);
});
return {resident_id:id,capabilities:['lazy-v1']};
'''
        damage_path = scripts/'damage_curve_probe.js'
        script = {'id':hashlib.sha1(str(damage_path.resolve()).casefold().encode()).hexdigest(),
                  'name':damage_path.stem,'path':str(damage_path.resolve())}
        key = '__e0e1RuntimeToggle__'+script['id']
        damage = build_runtime_toggle_enable_expression(script, damage_path.read_text(encoding='utf-8-sig'),key)
        stop = build_runtime_toggle_disable_expression(key)
        def once(names):
            return 'async function(){' + '\n'.join('await (async function(){\n' +
                (scripts/name).read_text(encoding='utf-8-sig') + '\n})();' for name in names) + '\nreturn true;}'
        bundle = '{resident:function(id){\n'+resident+'\n},damageEnable:function(){return '+damage+'\n;},'+ \
                 'damageStop:function(){return '+stop+'\n;},perf:'+once(('runtime_perf_probe.js',))+',treasure:'+once(('treasure_map_dump.js',))+',treasureOverlay:'+once(('treasure_map_overlay.js',))+ \
                 ',season:'+once(('season_bloodmoon.js',))+',seasonRecorder:'+once(('season_recorder.js',))+',dismissStartup:function(){\n'+manager.joinpath('startup_cleanup.js').read_text(encoding='utf-8-sig')+'\nreturn dismissStartupPage(g);}}'
        template = manager.joinpath('douyin_bridge.js').read_text(encoding='utf-8')
        legion_source=manager.joinpath('legion_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',legionRead:async function(id){\n'+legion_source+'\nreturn readLegionPerspective(g,id);}}'
        bundle=bundle[:-1]+',legionBargainRead:async function(){\n'+legion_source+'\nreturn await readLegionBargain(g);}}'
        insight_source=manager.joinpath('season_insight_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',seasonInsight:async function(op,args){\n'+insight_source+'\nreturn await seasonInsight(g,op,args);}}'
        boss_source=manager.joinpath('legion_boss_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',legionBossRead:async function(){\n'+boss_source+'\nreturn await readLegionCrossBoss(g);}}'
        flag_source=manager.joinpath('flag_upgrade_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',flagUpgradeRead:async function(){\n'+flag_source+'\nreturn await readFlagUpgrade(g);}}'
        from .build_info import current as current_build
        # 发行版只开放酆都拍卖：VM 侧同样拒绝鬼门关拍卖助手。
        auction_guard="if(kind!=='theater')throw Error('发行版不开放拍卖助手');\n" if current_build().is_release else ''
        auction_source=manager.joinpath('auction_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',auctionCall:async function(op,keys,kind){\n'+auction_guard+auction_source+'\nreturn await auctionCommand(g,op,keys,kind);}}'
        material = template.replace('__BRIDGE_STATIC_SCRIPTS__',bundle)
        self.build = sha((self.token+material).encode())
        return material.replace('__BRIDGE_TOKEN__',json.dumps(self.token)).replace('__BRIDGE_BUILD__',json.dumps(self.build))

    def prepare(self):
        packages = self.root / 'resource/packages' / APPID
        versions = [p for p in packages.iterdir() if p.is_dir() and re.fullmatch(r'\d+\.\d+\.\d+', p.name)] if packages.exists() else []
        if not versions:
            raise RuntimeError('未找到抖音游戏缓存，请先打开一次《遗弃之地》')
        folder = max(versions, key=lambda p: tuple(map(int, p.name.split('.'))))
        target = folder / 'game.js'
        # Resolve before write so a cache junction cannot redirect the patch elsewhere.
        if target.resolve().parent.parent != packages.resolve():
            raise RuntimeError('游戏缓存路径发生重定向，未写入')
        current = target.read_bytes()
        backup = self.settings / f'{folder.name}.original.js'
        receipt_path = self.settings / f'{folder.name}.patch.json'
        if MARKER in current:
            if not backup.exists() or not receipt_path.exists():
                raise RuntimeError('发现已有抖音补丁但缺少匹配备份，不覆盖')
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            original = backup.read_bytes()
            if sha(original) != receipt['original'] or sha(current) != receipt['patched']:
                raise RuntimeError('抖音缓存或备份已变化，不覆盖')
        else:
            if b'e0e1-douyin-factory-v1' in current:
                raise RuntimeError('请先恢复旧实验补丁，再使用插件管理器连接')
            original = current
        if len(ANCHOR.findall(original)) != 1:
            raise RuntimeError('游戏入口结构已变化，未注入；请更新适配')
        source = self.compiled_source()
        injection = MARKER + b'\n' + source.encode() + b'\n'
        patched = ANCHOR.sub(lambda match: match[1] + injection, original, count=1)
        changed = patched != current
        if changed:
            if backup.exists() and backup.read_bytes() != original:
                raise RuntimeError('该版本备份与当前原始文件不一致，不覆盖')
            backup.write_bytes(original)
            # Save recovery metadata first; after a failed write, verification refuses reuse.
            atomic_json(receipt_path, {'target': str(target), 'original': sha(original), 'patched': sha(patched)})
            target.write_bytes(patched)
            if sha(target.read_bytes()) != sha(patched):
                raise RuntimeError('抖音缓存写入后校验失败')
        previous_version = self.version
        self.version = folder.name
        if changed or previous_version != self.version:
            LOG.info('抖音缓存准备：版本=%s 修改=%s 入口=%s 备份=%s build=%s',
                     self.version,changed,target,backup,self.build[:12])
        return changed

    @staticmethod
    def _fresh(value):
        """状态是否仍可信。窗口在后台时，宿主会让页面整体停顿（实测最长 39 秒）后继续原会话，
        这时放宽到 60 秒，否则会误判成游戏退出并中断任务；前台仍按 5 秒判断。"""
        network = value.get('network') if isinstance(value.get('network'), dict) else {}
        keep = value.get('keep_alive') if isinstance(value.get('keep_alive'), dict) else {}
        hidden = value.get('phase') == 'running' and (network.get('frames_stopped') is True or keep.get('background') is True)
        return 0 <= time.time() * 1000 - value.get('at', 0) < (HIDDEN_STALL_MS if hidden else 5000)

    def status(self):
        try:
            value = json.loads(self.mailbox('state').read_text(encoding='utf-8-sig'))
            if (value.get('token') == self.token and value.get('build') == self.build
                    and value.get('appid') == APPID and value.get('protocol') == 'static-v1' and isinstance(value.get('runtime'), str)
                    and self._fresh(value)):
                self._last_status = value
                return value
        except (OSError, ValueError, TypeError):
            value = self._last_status
            if value and value.get('build') == self.build and self._fresh(value):
                return value
        return None

    def command_probe(self, sequence=None):
        """命令未完成时的游戏端快照：是否已取走命令、是否忙、心跳多久没更新、主线程最长卡顿。"""
        try:
            value = json.loads(self.mailbox('state').read_text(encoding='utf-8-sig'))
            if not isinstance(value, dict) or value.get('token') != self.token:
                return {'state': 'unreadable'}
        except (OSError, ValueError, TypeError) as exc:
            return {'state': type(exc).__name__}
        last = value.get('lastSequence')
        stall = value.get('stall') if isinstance(value.get('stall'), dict) else {}
        probe = {'phase': value.get('phase'), 'busy': value.get('busy'), 'hall': value.get('hall'),
                 'heartbeat_age_ms': round(time.time() * 1000 - float(value.get('at') or 0)),
                 'last_sequence': last, 'stall_count': stall.get('count'), 'stall_last_ms': stall.get('last'),
                 'stall_max_ms': stall.get('max'), 'bridge_error': str(value.get('error') or '')[:200]}
        if sequence is not None and isinstance(last, int):
            probe['picked_up'] = last >= sequence
        return probe

    def log_diagnostics(self):
        """Read only allowlisted fields. Never log tokens, commands or battle data."""
        reason='ok';value={};path=self.mailbox('state')
        try:
            value=json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(value,dict):raise ValueError('state is not an object')
            age=time.time()*1000-float(value.get('at',0))
            if not math.isfinite(age):raise ValueError('invalid heartbeat timestamp')
            if value.get('token')!=self.token:reason='token_mismatch'
            elif value.get('build')!=self.build:reason='build_mismatch_need_reenter'
            elif value.get('appid')!=APPID:reason='appid_mismatch'
            elif value.get('protocol')!='static-v1':reason='protocol_mismatch'
            elif not 0<=age<5000:reason='stale_heartbeat'
        except (OSError,ValueError,TypeError) as exc:
            reason=type(exc).__name__;value={};age=None
        key=(reason,value.get('runtime'),value.get('resident'),value.get('phase'),value.get('game'),value.get('hall'))
        now=time.monotonic()
        if key==self._diagnostic_key and now<self._next_diagnostic:return
        self._diagnostic_key=key;self._next_diagnostic=now+60
        fields={k:value.get(k) for k in ('runtime','resident','phase','game','hall','busy','resident_stopped',
                'resident_pending','reusable','cleanup_pending','lastSequence')}
        fields.update(reason=reason,heartbeat_age_ms=round(age) if age is not None else None,
                      expected_build=self.build[:12],actual_build=str(value.get('build') or '')[:12],
                      cache_version=self.version,state_exists=path.exists())
        # Keep errors bounded; some SDK errors contain the full JS stack.
        fields['bridge_error']=str(value.get('error') or '')[:500]
        fields['cleanup_error']=str(value.get('cleanup_error') or '')[:300]
        fields['stall']=value.get('stall')
        # The last written state survives a frozen or closed game: it tells whether it was hidden.
        fields['network']=self._network_summary(value) if value else None
        fields['storage_reserve']=value.get('storage_reserve')
        fields['storage_cleanup']=value.get('storage_cleanup')
        LOG.info('抖音连接诊断：%s',json.dumps(fields,ensure_ascii=False))

    @staticmethod
    def _network_summary(value):
        network = value.get('network') if isinstance(value.get('network'), dict) else {}
        keep = value.get('keep_alive') if isinstance(value.get('keep_alive'), dict) else {}
        loop = value.get('loop') if isinstance(value.get('loop'), dict) else {}
        return {'background': keep.get('background'), 'protected': keep.get('active'),
                'loop': {name: loop.get(name) for name in
                         ('hooked', 'driving', 'native_frames', 'driven_frames', 'driven_timers', 'frame_max_ms')},
                'stall': value.get('stall') if isinstance(value.get('stall'), dict) else None,
                'loop_error': str(loop.get('error') or '')[:200],
                **{name: network.get(name) for name in
                   ('state', 'frames_stopped', 'frame_gap_ms', 'check_gap_max_ms', 'clock_gap_max_ms',
                    'clock_lag_max_ms', 'pushes', 'clock', 'clock_ticks')},
                'clock_error': str(network.get('clock_error') or '')[:200],
                'push_error': str(network.get('push_error') or '')[:200],
                'error': str(network.get('error') or '')[:200]}

    def log_network(self):
        """把游戏端的网络事件逐条写入日志；只记录，不触发重连或任何游戏操作。"""
        try:
            value = json.loads(self.mailbox('state').read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, TypeError):
            return
        if not isinstance(value, dict) or value.get('token') != self.token or value.get('build') != self.build:
            return
        network = value.get('network')
        if not isinstance(network, dict):
            return
        if value.get('runtime') != self._network_runtime:
            self._network_runtime = value.get('runtime')
            self._network_seq = 0
            self._next_network_summary = 0.0
            self._network_error = ''
            self._network_clock = None
            self._loop_error = ''
            self._loop_frames = None
        events = network.get('events')
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict) or type(event.get('seq')) is not int or event['seq'] <= self._network_seq:
                continue
            if self._network_seq and event['seq'] > self._network_seq + 1:
                LOG.warning('抖音网络：有 %s 条较早的事件未及时读取', event['seq'] - self._network_seq - 1)
            self._network_seq = event['seq']
            self._log_network_event(event)
        summary = self._network_summary(value)
        error = summary['error'] or summary['push_error']
        if error != self._network_error:
            self._network_error = error
            if error:
                LOG.warning('抖音网络保护异常：%s', error)
        # 页面定时器在后台会被限到每分钟一次，要靠独立时钟；没有时钟就明确提示保护撑不过一分钟。
        clock = (summary['clock'], summary['clock_error'])
        if clock != self._network_clock and (summary['clock_ticks'] or summary['clock_error']):
            self._network_clock = clock
            if summary['clock_ticks']:
                LOG.info('抖音后台时钟：%s%s', {'worker': '独立线程', 'audio': '静音音频'}.get(clock[0], clock[0]),
                         f'（{clock[1]}）' if clock[1] else '')
            else:
                LOG.warning('抖音后台时钟未启动，后台约一分钟后可能断线：%s', clock[1])
        if summary['loop_error'] != self._loop_error:
            self._loop_error = summary['loop_error']
            if self._loop_error:
                LOG.warning('抖音后台主循环异常：%s', self._loop_error)
        now = time.monotonic()
        if not (summary['background'] or summary['frames_stopped']):
            self._loop_frames = None
        elif now >= self._next_network_summary:
            self._next_network_summary = now + 60
            LOG.info('抖音后台网络：%s', json.dumps(summary, ensure_ascii=False))
            # 连接正常不等于游戏在跑：主循环一分钟没有前进，就是“在线但没挂机”。
            counts = [summary['loop'][name] for name in ('native_frames', 'driven_frames')]
            frames = sum(counts) if all(type(count) is int for count in counts) else None
            if frames is not None and frames == self._loop_frames and summary['protected']:
                LOG.warning('抖音后台主循环没有推进：连接可能正常，但游戏没有真正运行')
            self._loop_frames = frames

    @staticmethod
    def _log_network_event(event):
        def number(name):
            item = event.get(name)
            return item if isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item) else None
        names = {'background': '游戏切到后台', 'foreground': '游戏回到前台', 'frames_stopped': '画面回调已停止',
                 'frames_resumed': '画面回调已恢复', 'connected': '连接已建立', 'disconnected': '连接断开',
                 'closed': '连接已终止'}
        causes = {'socket_close': '底层连接被关闭', 'socket_error': '底层连接出错',
                  'heartbeat_timeout': '超过心跳时限未收到数据', 'unknown': '未捕获到底层关闭事件'}
        kind = str(event.get('type') or '')
        parts = ['后台' if event.get('background') else '前台', f"画面停止={(number('frame_gap_ms') or 0) / 1000:.1f}s"]
        if event.get('link'):
            parts.insert(0, '血月战场连接' if event['link'] == 'battle' else '主连接')
        if kind == 'connected' and event.get('restored'):
            parts.append('游戏自身恢复了原会话')
        if kind in ('disconnected', 'closed'):
            if event.get('cause'):
                parts.append(f"原因={causes.get(event['cause'], str(event['cause'])[:40])}")
            parts.append(f"代码={'无' if number('code') is None else event['code']}")
            detail = ' '.join(str(event.get('reason') or '').split())[:200]
            parts.append(f"说明={detail or '无'}")
            lost = number('lost_at')
            if lost and number('at') and event['at'] - lost >= 1000:
                parts.append(f"实际关闭于{(event['at'] - lost) / 1000:.0f}秒前")
        at = number('at')
        try:
            parts.append('时间=' + time.strftime('%H:%M:%S', time.localtime(at / 1000)))
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        LOG.log(logging.WARNING if kind in ('disconnected', 'closed') else logging.INFO,
                '抖音网络：%s；%s', names.get(kind, kind[:40]), '；'.join(parts))

    def restore(self):
        restored = []
        for path in self.settings.glob('*.patch.json'):
            receipt = json.loads(path.read_text(encoding='utf-8'))
            target = Path(receipt['target'])
            packages = (self.root / 'resource/packages' / APPID).resolve()
            if target.resolve().parent.parent != packages or target.name != 'game.js':
                raise RuntimeError('备份清单路径无效，不恢复')
            if not target.exists():
                continue  # The client may have removed an old version.
            original = path.with_name(path.name.replace('.patch.json', '.original.js')).read_bytes()
            current = sha(target.read_bytes())
            if sha(original) != receipt['original']:
                raise RuntimeError('原文件备份校验失败，不恢复')
            if current == receipt['original']:
                continue
            if current != receipt['patched']:
                raise RuntimeError('游戏文件已有其他修改，不恢复')
            target.write_bytes(original)
            if sha(target.read_bytes()) != receipt['original']:
                raise RuntimeError('恢复后校验失败')
            restored.append(str(target))
        return restored


class _LocalCommands:
    """Only adapt the existing expression builder's calls; no debugger is exposed."""
    def __init__(self, transport):
        self.transport = transport
        self.reconnect_task = None

    def on(self, *args):
        pass

    def is_connected(self):
        status = self.transport.cache.status()
        return bool(status and status['runtime'] == self.transport.runtime)

    async def connect(self, *args, **kwargs):
        await self.transport.connect(None)

    async def close(self):
        pass

    async def send(self, *args, **kwargs):
        raise RuntimeError('抖音使用结构化命令，不提供动态 JS / CDP 执行')


class DouyinTransport(PluginTransport):
    TARGET_APPID = APPID
    platform_name = '抖音 PC'
    shutdown_timeout = 4.0

    def __init__(self, cache):
        self.cache = cache
        self.runtime = None
        self._sequence = 0
        self._sequence_runtime = None
        self._closing_requested = False
        self._detached = False
        self._pending_file = None
        self._file_lock = asyncio.Lock()
        self._idle_recovery = None
        self._next_idle_recovery = 0.0
        self._logged_rpc = set()
        super().__init__(cdp=_LocalCommands(self))

    async def connect(self, port=None):
        status = self.cache.status()
        if not status:
            raise RuntimeError('等待抖音本地通道，请退出并重新进入小游戏')
        self.runtime = status['runtime']
        self.context_id = self.runtime
        self.connected = True

    async def _appid(self):
        return APPID if self.cdp.is_connected() else ''

    async def probe(self):
        status = self.cache.status()
        if not status:
            self.connected = False
            self.invalidate()
            return {'appid': '', 'ready': False, 'context_id': None, 'resident_id': None}
        if self.session_id and status.get('resident') == self.session_id and self.session_id in self._owned_ids:
            atomic_json(self.cache.mailbox('lease'), {'token': self.cache.token,
                        'runtime': status['runtime'], 'resident': self.session_id, 'at': time.time() * 1000})
        if self.runtime != status['runtime']:
            self.invalidate()
            self._logged_rpc.clear()
            self.runtime = status['runtime']
        self.connected = True
        self.context_id = self.runtime
        if status.get('resident') in self._owned_ids:
            self.session_id = status['resident']
        return {'appid': APPID, 'ready': bool(status.get('game') and status.get('hall')),
                'context_id': self.context_id, 'resident_id': status.get('resident'),
                'resident_stopped': status.get('resident_stopped'), 'reusable': status.get('reusable'),
                'message': '链路已连接，首次挂载请关闭游戏弹窗并返回大厅' if not status.get('hall') else ''}

    def begin_shutdown(self):
        """独立于命令队列通知游戏停止本实例；不重发或取消业务请求。"""
        self._closing_requested = True
        resident = self.session_id
        if not resident and self._pending_file and self._pending_file.get('action') == 'install':
            resident = self._pending_file.get('args', {}).get('id')
        if resident and self.runtime:
            atomic_json(self.cache.mailbox('shutdown'), {'token':self.cache.token, 'runtime':self.runtime, 'resident':resident})

    def detach_for_shutdown(self):
        """只停止本地等待，保留未确认命令记录，不代表远端操作已取消。"""
        self._detached = True
        self.connected = False
        self.invalidate()

    async def _reply(self, pending, timeout_ms=None):
        until = None if timeout_ms is None else time.monotonic() + timeout_ms / 1000
        next_notice = time.monotonic() + 5.0
        while True:
            if time.monotonic() >= next_notice:
                bridge=self.cache.status() or {}
                logging.getLogger('plugin_manager').warning(
                    '抖音命令仍在等待回执：action=%s id=%s bridge_phase=%s busy=%s cleanup=%s chunk=%s 游戏端=%s',
                    pending.get('action'),pending.get('id'),bridge.get('phase'),bridge.get('busy'),
                    bridge.get('cleanup_pending'),pending.get('_reply_ack'),
                    json.dumps(self.cache.command_probe(pending.get('sequence')),ensure_ascii=False))
                next_notice = time.monotonic() + 10.0
            if self._detached:
                raise ContextDestroyed('插件已退出本地等待；远端操作结果未知，不重发')
            status = self.cache.status()
            if until is not None and status and time.time() * 1000 - status['at'] > 2000:
                # 页面停顿时命令没有机会执行，恢复后再给几秒；停顿过久 status 会失效，不会无限等。
                until = max(until, time.monotonic() + 5)
            if status and status['runtime'] != pending['runtime']:
                self._pending_file = None
                self._inflight = None
                self.invalidate()
                raise ContextDestroyed('抖音游戏上下文已重建，旧命令不重发')
            try:
                response = json.loads(self.cache.mailbox('response').read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                response = {}
            if (response.get('token') == self.cache.token and response.get('runtime') == pending['runtime']
                    and response.get('id') == pending['id']):
                if response.get('chunked') is True:
                    parts = pending.setdefault('_reply_parts', [])
                    index = response.get('index')
                    data = response.get('data')
                    if type(index) is not int or not isinstance(data, str) or index < 0 or index > len(parts):
                        raise RuntimeError('抖音回执分块序号无效，操作不会重发')
                    if index == len(parts):
                        parts.append(data)
                        pending['_reply_chars'] = pending.get('_reply_chars',0) + len(data)
                        # Timeout measures lack of progress, not total report size.
                        if timeout_ms is not None:
                            until = time.monotonic() + timeout_ms / 1000
                    elif parts[index] != data:
                        raise RuntimeError('抖音回执分块内容变化，操作不会重发')
                    if pending.get('_reply_ack') != index:
                        atomic_json(self.cache.mailbox('response-ack'), {
                            'token': self.cache.token, 'runtime': pending['runtime'],
                            'id': pending['id'], 'index': index})
                        pending['_reply_ack'] = index
                    if not response.get('final'):
                        if until is not None and time.monotonic() >= until:
                            raise asyncio.TimeoutError('抖音回执分块等待超时，操作不会重发')
                        await asyncio.sleep(.01)
                        continue
                    response = json.loads(''.join(parts))
                    if (response.get('token') != self.cache.token or response.get('runtime') != pending['runtime']
                            or response.get('id') != pending['id']):
                        raise RuntimeError('抖音分块回执身份不匹配，操作不会重发')
                    pending.pop('_reply_parts', None)
                    pending.pop('_reply_ack', None)
                else:
                    atomic_json(self.cache.mailbox('response-ack'), {
                        'token': self.cache.token, 'runtime': pending['runtime'], 'id': pending['id']})
                    pending.pop('_reply_parts', None)
                    pending.pop('_reply_ack', None)
                self._pending_file = None
                self.cache.discard_command(pending['runtime'], pending.get('sequence'))
                if not response.get('ok'):
                    raise RuntimeError(response.get('error') or '抖音脚本执行失败')
                return response.get('value')
            if until is not None and time.monotonic() >= until:
                raise asyncio.TimeoutError('抖音命令终态未确认，不会重发；请保持游戏运行')
            await asyncio.sleep(.05)

    async def optional_controls(self, config):
        # Static channel uses its existing configure command; never dynamic JS.
        await self.call('configure', config)

    async def automation_overlay(self, payload):
        # 与 heartbeat 共用状态文件，不进入可能正在等待业务回执的 _file_lock。
        status = self.cache.status()
        if not status or status.get('runtime') != self.runtime or status.get('resident') != self.session_id:
            return None
        atomic_json(self.cache.mailbox('automation'), {'token': self.cache.token,
                    'runtime': self.runtime, 'resident': self.session_id, 'at': time.time() * 1000, 'payload': payload})
        return status.get('automation')

    async def _evaluate(self, *args, **kwargs):
        raise RuntimeError('抖音静态通道不执行动态 JS')

    async def _rpc(self, action, args=None, timeout_ms=10000):
        async with self._file_lock:
            cleanup = action in ('idle', 'damage-stop', 'perf-stop') or (action == 'call' and (args or {}).get('op') == 'stop') or (action == 'season-call' and (args or {}).get('name') == 'stop')
            if self._detached or self._closing_requested and not cleanup:
                raise ContextDestroyed('插件正在退出，不再发送新操作')
            if self._pending_file:
                # 上一条命令的调用方已超时放弃，但游戏可能只是忙（例如批量模拟），回执稍后才到。
                # 先接着等它的回执（不重发），确认后再发本条，避免一次超时卡死后续所有命令。
                old=self._pending_file
                waiting=time.monotonic()
                try:
                    await self._reply(old, timeout_ms)
                    LOG.info('上一条抖音命令的回执迟到 %.1fs 后收到，继续发送：旧 action=%s 新 action=%s',
                             time.monotonic()-waiting,old.get('action'),action)
                except asyncio.TimeoutError:
                    LOG.warning('上一条抖音命令仍无回执，本条未发送：旧 action=%s id=%s 新 action=%s 游戏端=%s',
                                old.get('action'),old.get('id'),action,
                                json.dumps(self.cache.command_probe(old.get('sequence')),ensure_ascii=False))
                    raise CommandPending('前次抖音命令未确认，禁止发送新命令') from None
                except ContextDestroyed:
                    raise
                except RuntimeError:
                    # 上一条命令自身执行失败；它的回执已确认，与本条无关。
                    if self._pending_file:
                        raise
            if not self.cdp.is_connected():
                raise ContextDestroyed('抖音本地通道尚未连接或上下文已变化')
            if self._sequence_runtime != self.runtime:
                # 游戏只等「已处理序号 + 1」这个文件，换了会话要跟着重新计数。
                self.cache.clear_commands()
                self._sequence, self._sequence_runtime = 0, self.runtime
            self._sequence = max(self._sequence, (self.cache.status() or {}).get('lastSequence') or 0)+1
            command = {'token':self.cache.token,'runtime':self.runtime,'id':uuid.uuid4().hex,
                       'sequence':self._sequence,'action':action,'args':args or {},
                       'deadline':time.time()*1000+timeout_ms}
            key=(self.runtime,action,str((args or {}).get('op') or (args or {}).get('name') or ''))
            first=key not in self._logged_rpc
            self._logged_rpc.add(key)
            started=time.monotonic()
            if first:
                LOG.info('抖音命令开始：action=%s op=%s id=%s runtime=%s timeout_ms=%s',action,key[2],command['id'],self.runtime,timeout_ms)
            self._pending_file=command
            try:
                try:
                    await atomic_json_async(self.cache.command_path(self.runtime,self._sequence),command)
                except (OSError,ValueError):
                    self._pending_file=None
                    self._sequence-=1   # 没有发出去，序号留给下一条，否则游戏会一直等这个文件
                    raise
                result=await self._reply(command,timeout_ms)
                elapsed=time.monotonic()-started
                if first or elapsed>=1:
                    LOG.info('抖音命令完成：action=%s op=%s id=%s elapsed=%.3fs result_type=%s chunk_chars=%s',
                             action,key[2],command['id'],elapsed,type(result).__name__,command.get('_reply_chars',0))
                return result
            except Exception as exc:
                LOG.exception('抖音命令失败：action=%s op=%s id=%s elapsed=%.3fs error_type=%s 游戏端=%s',
                              action,key[2],command['id'],time.monotonic()-started,type(exc).__name__,
                              json.dumps(self.cache.command_probe(command['sequence']),ensure_ascii=False))
                self.cache.log_diagnostics()
                raise

    async def install(self):
        probe=await self.probe()
        if not probe['ready'] or probe['appid']!=APPID:
            raise RuntimeError('必须确认遗弃之地大厅就绪后才能注入')
        if probe['resident_id'] and probe['resident_id']!=self.session_id:
            if probe.get('reusable') is not True:
                raise RuntimeError('旧插件实例仍在运行或收尾，当前功能未就绪；请完全退出小游戏后重新进入')
            logging.getLogger('plugin_manager').info('旧抖音实例已停止且无在途操作，准备安全接管：%s',probe['resident_id'])
        async with self._lock:
            if self._inflight is not None:
                raise ExecutionUncertain('前次命令未确认，不安装新实例')
            generation=self._generation
            sid=self.session_id or uuid.uuid4().hex
            receipt=await self._rpc('install',{'id':sid})
            if await self._rpc('ping',timeout_ms=5000) != 2:
                raise RuntimeError('抖音插件挂载后健康检查无回执')
            if generation!=self._generation or not isinstance(receipt,dict) or receipt.get('resident_id')!=sid:
                raise RuntimeError('抖音驻留脚本安装回执不匹配')
            self.session_id=sid
            self._owned_ids.add(sid)
            await self.damage_stop()
            return sid

    async def call(self, op, payload=None):
        async with self._lock:
            if self._inflight is not None:
                raise ExecutionUncertain('上一条命令终态未经确认，禁止发送新命令')
            if not self.session_id or not self.cdp.is_connected():
                raise RuntimeError('当前抖音游戏会话尚未注入或已失效')
            generation=self._generation
            self._inflight={'id':self.session_id,'context':self.runtime}
            timeout=150000 if op in ('tomb_raid','tomb_fill','tomb_targets','arena_challenge','free_summon') else (60000 if op.startswith('desire_compose_') or op in ('pet_fodder_merge','pet_hatch_claim') else 30000)
            job=asyncio.create_task(self._rpc('call',{'id':self.session_id,'op':op,'payload':payload or {}},timeout))
            cancelled=False
            try:
                try:
                    receipt=await asyncio.shield(job)
                except asyncio.CancelledError:
                    cancelled=True
                    receipt=await asyncio.shield(job)
                if generation!=self._generation or not isinstance(receipt,dict):
                    raise ExecutionUncertain('抖音游戏回执失效，不重复操作')
                diagnostics = receipt.get('ui_diagnostics')
                if isinstance(diagnostics, list):
                    for detail in diagnostics[:32]:
                        if isinstance(detail, str):
                            LOG.info('UI诊断：%s，%s', op, detail[:1000])
                status=receipt.get('status')
                if status in ('ok','unavailable','rejected'):
                    self._inflight=None
                if status in ('unavailable','rejected'):
                    if receipt.get('recovered_home') is True:
                        error = ListTimeoutError if receipt.get('list_timeout') is True else TaskDeferredError
                        raise error(receipt.get('message','导航已恢复，本轮延后'))
                    raise RetryableTaskError(receipt.get('message','游戏操作未获准'))
                if status!='ok':
                    raise ExecutionUncertain(receipt.get('message','游戏操作结果未知'))
                if cancelled:
                    raise asyncio.CancelledError
                return receipt.get('value')
            except (RuntimeError,asyncio.TimeoutError) as exc:
                if isinstance(exc,(ExecutionUncertain,RetryableTaskError)):
                    raise
                if EXPIRED_MESSAGE in str(exc):
                    # 游戏端取到命令时已过期，明确没有执行，可以稍后重试。
                    self._inflight=None
                    raise RetryableTaskError('游戏在后台停顿，命令未执行，稍后重试') from exc
                raise ExecutionUncertain(f'抖音命令已发出但未确认：{exc}') from exc

    async def wait_idle(self):
        async with self._lock:
            # The sender holds this lock until it has finished reading and
            # acknowledging the receipt. Only resume a receipt it left behind.
            async with self._file_lock:
                if self._pending_file:
                    try:
                        await self._reply(self._pending_file)
                    except ContextDestroyed:
                        raise
                    except RuntimeError:
                        if self._pending_file:
                            raise
            while self._inflight:
                pending=self._inflight
                status=self.cache.status()
                if status and status['runtime']!=pending['context']:
                    self._inflight=None
                    return
                state=await self._rpc('idle')
                if isinstance(state,dict) and (state.get('gone') or state.get('id')==pending['id'] and state.get('pending') is False):
                    self._inflight=None
                    return
                await asyncio.sleep(.2)

    def poll_commands_ready(self):
        """Check the mailbox without waiting in the main UI poll."""
        if self._lock.locked() or self._file_lock.locked():
            return False
        if not self._pending_file and not self._inflight:
            return True
        if self._closing_requested or self._detached:
            return False
        if (self._idle_recovery is None or self._idle_recovery.done()) and time.monotonic()>=self._next_idle_recovery:
            self._idle_recovery=asyncio.create_task(self._recover_idle())
        return False

    async def _recover_idle(self):
        try:
            await asyncio.wait_for(self.wait_idle(),timeout=2.0)
        except (TimeoutError, ContextDestroyed):
            pass
        except Exception as exc:
            LOG.debug('抖音在途命令终态暂无法确认：%s',exc)
        finally:
            self._next_idle_recovery=time.monotonic()+1.0

    async def damage_inject(self):
        result=await self._rpc('damage-inject',timeout_ms=20000)
        if not isinstance(result,dict) or not result.get('enabled'):
            raise RuntimeError('原伤害脚本未启用')
        self._damage_persistent='damage'
        return result

    async def damage_stop(self):
        result=await self._rpc('damage-stop')
        self._damage_persistent=''
        return result

    async def perf_start(self): return await self._rpc('perf-start')
    async def perf_snapshot(self): return await self._rpc('perf-status')
    async def perf_stop(self): return await self._rpc('perf-stop')
    async def battle_assist_timing(self): return await self._rpc('battle-assist-timing', timeout_ms=2000)
    async def dismiss_startup(self): return await self._rpc('dismiss-startup', timeout_ms=2000)
    async def auction_call(self, op, payload=None, *, kind='war'):
        from .build_info import current as current_build
        if op not in ('status','prepare','arm','stop') or kind not in ('war','theater'):raise ValueError('未知拍卖操作')
        if current_build().is_release and kind!='theater':raise RuntimeError('发行版不开放拍卖助手')
        return await self._rpc('auction-call',{'op':op,'keys':(payload or {}).get('keys',[]),'kind':kind},timeout_ms=4000)
    async def season_capture(self):
        return await self._rpc('season-capture', timeout_ms=3000)

    async def season_insight(self, op, args=None):
        if op not in ('open_view','history','ranks','reports','replay','replay_status','statistics','legion_roster','guard_count','live_roster','passive'):raise ValueError('未知血月数据操作')
        return await self._rpc('season-insight',{'op':op,'args':args or {}},timeout_ms=3000 if op in ('live_roster','passive') else 15000)
    async def legion_read(self, legion_id=None):
        return await self._rpc('legion-read', {'id':legion_id}, timeout_ms=8000)
    async def legion_boss_read(self):
        return await self._rpc('legion-boss-read', {}, timeout_ms=30000)
    async def legion_bargain_read(self):
        return await self._rpc('legion-bargain-read', {}, timeout_ms=5000)
    async def flag_upgrade_read(self):
        return await self._rpc('flag-upgrade-read', {}, timeout_ms=15000)
    async def legion_scan_call(self, op, value=None):
        raise RuntimeError('已停用阴司扫描和批量资料查询')

    async def friend_simulation(self, op, **args):
        return await self._rpc('friend-simulation', dict(op=op, **args))

    async def damage_status(self): return await self._rpc('damage-status')
    async def damage_snapshot(self,cursor=None): return await self._rpc('damage-snapshot',{'cursor':cursor},timeout_ms=30000)
    async def damage_debug(self): return await self._rpc('damage-debug')
    async def damage_reset(self): return await self._rpc('damage-reset')
    async def treasure_inject(self): return await self._rpc('treasure-inject',timeout_ms=20000)
    async def treasure_dump(self): return await self._rpc('treasure-dump',timeout_ms=20000)
    async def treasure_overlay(self,on): return await self._rpc('treasure-overlay',{'on':bool(on)},timeout_ms=20000)
    async def treasure_status(self): return await self._rpc('treasure-status')
    async def season_inject(self): return await self._rpc('season-inject',timeout_ms=20000)
    async def season_call(self,name,payload=None): return await self._rpc('season-call',{'name':name,'payload':payload or {}},timeout_ms=30000)
    async def season_record(self, op, payload=None):
        if op not in ('configure', 'status', 'pull', 'stop'):
            raise ValueError('不支持的录制命令')
        return await self._rpc('season-record', {'op': op, 'payload': payload or {}}, timeout_ms=30000)

    async def close(self):
        # Remove persistent damage registration and stop its current controller.
        if self._damage_persistent and self.connected and self.cdp.is_connected():
            await self.damage_stop()
        self.connected = False
        self.invalidate()


class DouyinService(QObject):
    state_changed = Signal(dict)
    player_id_changed = Signal(str)

    def __init__(self, cache, parent=None):
        super().__init__(parent)
        self.cache = cache
        self.error = ''
        self._next_prepare = 0
        self._last_player_id = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)

    def _tick(self):
        if time.monotonic() >= self._next_prepare:
            try:
                self.cache.prepare()
                self.error = ''
            except Exception as exc:
                self.error = str(exc)
            self._next_prepare = time.monotonic() + 5
        self.cache.log_diagnostics()
        self.cache.log_network()
        state = self.snapshot()
        self.state_changed.emit(state)
        player_id = str(state.get('player_id') or '')
        if player_id != self._last_player_id:
            self._last_player_id = player_id
            self.player_id_changed.emit(player_id)

    def snapshot(self):
        state = self.cache.status()
        return {'status': 'running' if state else 'waiting', 'owner_key': '1', 'miniapp': bool(state),
                'transport_ready': bool(state), 'transport_key': 'douyin-local', 'cdp_port': 0,
                'miniapp_epoch': state['runtime'] if state else None, 'error': self.error,
                'player_id': str(state.get('player_id') or '') if state else '',
                'message': self.error or ('抖音本地通道已连接' if state else '抖音缓存已准备，请退出并重新进入《遗弃之地》')}

    def start_debug(self, record):
        self._tick()
        self.timer.start()

    def shutdown(self, wait=False):
        self.timer.stop()

    def stop_debug(self):
        self.shutdown()
