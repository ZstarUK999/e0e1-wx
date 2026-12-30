"""正式插件内部CDP客户端，复用本机Devtools服务；没有HTTP调试桥。"""
from __future__ import annotations

import asyncio
import contextlib
import sys
import hashlib
import json
import logging
import uuid
from pathlib import Path

from package.mcp_control.cdp_client import LocalCdpClient
from package.daily_tasks.scheduler import ExecutionUncertain, ListTimeoutError, RetryableTaskError, TaskDeferredError
from package.devtools.constants import MINIAPP_LOCATION_PROBE as LOCATION_PROBE, miniapp_appid_from_location
from package.plugin_manager.battle_assist import battle_assist_active
from package.js_injection.runtime_toggle import (
    disable_runtime_js_file,
    enable_runtime_js_file,
    remove_runtime_toggle_persistent_script,
)

LOG = logging.getLogger('plugin_manager.actions')
TARGET_APPID = 'wx6d5e82c174635a48'
GAME_PROBE = '''(() => {
const game=typeof UIManager!=='undefined' && typeof ROLE!=='undefined' && typeof System!=='undefined';
const ui=globalThis.UIManager && UIManager.ins,cfg=globalThis.CommonUICfgId;
return {game,hall:!!(ui && cfg && ui.findOpen(cfg.MainUI)),
ready_ui:!!(game && ui && cfg && Number(globalThis.ROLE.id)>0),
resident_id:globalThis.__e0e1PluginRuntime?globalThis.__e0e1PluginRuntime.id:null};
})()'''


class SessionCdpClient(LocalCdpClient):
    def _schedule_reconnect(self):
        # 正式插件由新会话判活驱动重连，不跨断线等待/重播未决操作。
        self.transient_disconnected = False
        self._fail_all_pending(RuntimeError('游戏CDP连接断开'))


class CdpConnectionPending(RuntimeError):
    """连接握手尚未完成，等待下一轮重新建立连接。"""


class ContextDestroyed(RuntimeError):
    """CDP明确确认指定执行上下文不存在，而不是普通通信错误。"""


class CommandPending(RuntimeError):
    """上一条命令仍未收到回执，本次命令没有发出。可以稍后重试。"""


class _CdpBridge:
    """把 LocalCdpClient 适配成 runtime_toggle 需要的 bridge 接口。"""

    def __init__(self, cdp):
        self.cdp = cdp

    async def send_cdp_command(self, method, params=None, timeout=5.0):
        return await self.cdp.send(method, params or {}, timeout_ms=timeout * 1000)


class PluginTransport:
    TARGET_APPID = TARGET_APPID

    def __init__(self, cdp=None):
        self.cdp = cdp or SessionCdpClient(max_events=50)
        self.contexts = {}
        self.context_id = None
        self.session_id = None
        self._owned_ids = set()
        self._inflight = None
        self.port = None
        self.connected = False
        self._generation = 0
        self._damage_persistent = ""
        self._lock = asyncio.Lock()
        self._lazy_lock = asyncio.Lock()
        self._lazy_registered = set()
        self.cdp.on('Runtime.executionContextCreated', self._created)
        self.cdp.on('Runtime.executionContextDestroyed', self._destroyed)
        self.cdp.on('Runtime.executionContextsCleared', self._cleared)
        self.cdp.on('Runtime.consoleAPICalled', self._console)
        self.cdp.on('Runtime.exceptionThrown', self._exception)
        self._script_error_last = {}
        self._exception_tasks = set()
        self._error_capture_context = None
        self.unresponsive = False

    @staticmethod
    def _remote_text(arg):
        if not isinstance(arg, dict):
            return ''
        return str(arg.get('description') or arg.get('value', ''))[:2000]

    @staticmethod
    def _stack_text(stack):
        frames = []
        depth=0
        while stack and depth<4:
            frames.extend(stack.get('callFrames', [])[:64])
            stack=stack.get('parent');depth+=1
        return '\n'.join(f"  {f.get('functionName') or '<anonymous>'} "
                         f"{f.get('url', '')}:{f.get('lineNumber', 0)+1}:{f.get('columnNumber', 0)+1}"
                         for f in frames)

    def _script_error(self, message):
        # Preserve the first error immediately; repeated frame failures must not flood disk.
        import time
        now = time.monotonic()
        last = self._script_error_last.get(message)
        if last is not None and now-last < 30:
            return False
        if len(self._script_error_last) >= 100:
            self._script_error_last.clear()
        self._script_error_last[message] = now
        LOG.error('游戏脚本错误：%s', message)
        return True

    def _console(self,event):
        params=event.get('params',{})
        if self.context_id is None or params.get('executionContextId') != self.context_id: return
        args=params.get('args',[])
        values=[arg.get('value') for arg in args if isinstance(arg,dict)]
        if values and values[0] in ('[plugin.ui]','[plugin.error]','[plugin.diagnostic]','[plugin.exception]'):
            text=' '.join(str(value) for value in values[1:])
            if values[0]=='[plugin.exception]': self._script_error(text[:16000])
            elif values[0]=='[plugin.error]': LOG.error('%s',text)
            elif values[0]=='[plugin.diagnostic]':
                LOG.info('战斗诊断：%s', text[:8000])
                from .gate_log import record
                record(text)
            else: LOG.info('%s',text)
        elif params.get('type') in ('error', 'assert'):
            self._script_error(' '.join(self._remote_text(arg) for arg in args) +
                               '\n' + self._stack_text(params.get('stackTrace')))

    def _exception(self, event):
        details=event.get('params',{}).get('exceptionDetails',{})
        if self.context_id is None or details.get('executionContextId') != self.context_id: return
        message=self._remote_text(details.get('exception')) or details.get('text', '未捕获异常')
        fresh=self._script_error(message + f" {details.get('url', '')}:{details.get('lineNumber', 0)+1}" +
                           '\n' + self._stack_text(details.get('stackTrace')))
        obj=details.get('exception') or {}
        if fresh and obj.get('objectId'):
            try:loop=asyncio.get_running_loop()
            except RuntimeError:return
            if len(self._exception_tasks)>=3:return
            task=loop.create_task(self._exception_fields(obj['objectId'], self.context_id))
            self._exception_tasks.add(task)
            task.add_done_callback(self._exception_tasks.discard)

    async def _exception_fields(self, object_id, context):
        # Read data properties only. Never execute an exception object's getters.
        allowed={'name','message','errMsg','errno','code','status','reason','stack'}
        try:
            response=await self.cdp.send('Runtime.getProperties',
                {'objectId':object_id,'ownProperties':True,'generatePreview':False}, timeout_ms=1000)
            fields={}
            for prop in response.get('result',{}).get('result',[]):
                if prop.get('name') not in allowed or 'value' not in prop:continue
                value=prop['value']
                if value.get('type') in ('string','number','boolean','undefined'):
                    fields[prop['name']]=self._remote_text(value)
            if fields and context==self.context_id:
                self._script_error('异常对象详情 '+json.dumps(fields,ensure_ascii=False))
        except Exception:
            pass  # The original error/stack is already persisted even if the VM has stalled.


    def _created(self, event):
        ctx = event.get('params', {}).get('context', {})
        if type(ctx.get('id')) is int:
            self.contexts[ctx['id']] = ctx

    def _cleared(self, event):
        self._inflight = None
        self.invalidate()

    def _destroyed(self, event):
        cid = event.get('params', {}).get('executionContextId')
        if self._inflight and self._inflight['context'] == cid:
            self._inflight = None
        self.contexts.pop(cid, None)
        if cid == self.context_id:
            self.invalidate()

    def invalidate(self):
        self._insight_context=None
        self._lazy_registered.clear()
        self._error_capture_context=None
        self._heap_api_unavailable_context=None
        self._generation += 1
        self.context_id = self.session_id = None
        self.contexts.clear()

    async def connect(self, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('CDP端口无效')
        self.connected = False
        stage = 'WebSocket连接'
        try:
            await self.cdp.connect(f'ws://127.0.0.1:{port}', timeout_ms=3000)
            stage = 'Runtime.enable握手'
            await self.cdp.send('Runtime.enable', timeout_ms=5000)
        except (Exception, asyncio.CancelledError) as exc:
            self.port = None
            self.invalidate()
            with contextlib.suppress(Exception):
                await self.cdp.close()
            if isinstance(exc, TimeoutError):
                raise CdpConnectionPending(f'游戏CDP {stage}超时（端口{port}），等待自动重连') from exc
            raise
        self.port = port
        self.connected = True

    async def _evaluate(self, expression, context_id=None, timeout_ms=3000):
        generation = self._generation
        params = {'expression': expression, 'returnByValue': True, 'awaitPromise': True}
        if context_id is not None:
            params['contextId'] = context_id
        try:
            response = await self.cdp.send('Runtime.evaluate', params, timeout_ms=timeout_ms)
        except (TimeoutError, ConnectionError, OSError):
            self.unresponsive = True
            raise
        except RuntimeError as exc:
            try: details=json.loads(str(exc))
            except (ValueError,TypeError): details={}
            if details.get('code')==-32000 and details.get('message') in ('Cannot find context with specified id','Execution context was destroyed.'):
                if context_id is not None and generation == self._generation and context_id == self.context_id:
                    self._destroyed({'params': {'executionContextId': context_id}})
                    self.unresponsive = False
                raise ContextDestroyed(str(exc)) from exc
            self.unresponsive = True
            raise
        if context_id is not None and context_id == self.context_id:
            self.unresponsive = False
        root = response.get('result', {})
        if root.get('exceptionDetails'):
            raise RuntimeError(root['exceptionDetails'].get('text', '游戏JS执行异常'))
        return root.get('result', {}).get('value')

    async def _appid(self):
        return miniapp_appid_from_location(await self._evaluate(LOCATION_PROBE))

    async def probe(self):
        async with self._lock:
            if not self.connected or not self.cdp.is_connected():
                self.connected = False
                self.invalidate()
                return {'appid': '', 'ready': False, 'context_id': None, 'resident_id': None}
            appid = await self._appid()
            if appid != self.TARGET_APPID:
                self.invalidate()
                return {'appid': appid, 'ready': False, 'context_id': None, 'resident_id': None}
            candidates = ([self.context_id] if self.context_id is not None else []) + list(self.contexts)
            if not self.contexts:
                candidates += list(range(1, 65))
            for cid in dict.fromkeys(candidates):
                try:
                    data = await self._evaluate(GAME_PROBE, cid, timeout_ms=200)
                except (RuntimeError, asyncio.TimeoutError):
                    if not self.cdp.is_connected():
                        raise
                    continue
                if isinstance(data, dict) and data.get('game'):
                    if self.context_id is not None and self.context_id != cid:
                        self.invalidate()
                    self.context_id = cid
                    if self._error_capture_context != cid:
                        capture=Path(__file__).with_name('exception_capture.js').read_text(encoding='utf-8')
                        try:
                            receipt=await self._evaluate(capture,cid,timeout_ms=1000)
                            if not isinstance(receipt,dict) or receipt.get("installed") is not True:
                                raise RuntimeError("异常捕获安装未确认")
                            self._error_capture_context=cid
                            LOG.info("全局异常捕获已确认：上下文=%s；微信错误=%s；Promise=%s",cid,receipt.get("nativeError"),receipt.get("nativePromise"))
                        except Exception as exc:
                            LOG.warning('全局异常捕获安装失败：%s',type(exc).__name__)
                    if data.get('resident_id') in self._owned_ids:
                        self.session_id = data['resident_id']
                    return {'appid': appid, 'ready': bool(data.get('hall') or data.get('ready_ui')), 'context_id': cid, 'resident_id': data.get('resident_id')}
            self.invalidate()
            return {'appid': appid, 'ready': False, 'context_id': None, 'resident_id': None}

    async def install(self):
        probe = await self.probe()
        if not probe['ready'] or probe['appid'] != self.TARGET_APPID:
            raise RuntimeError('必须确认遗弃之地游戏运行环境就绪后才能注入')
        if probe['resident_id'] and probe['resident_id'] != self.session_id:
            raise RuntimeError('此游戏上下文已有其他插件实例；请关闭旧实例并重启游戏')
        async with self._lock:
            if self.context_id is None or self.context_id != probe['context_id'] or not self.connected:
                raise RuntimeError('大厅探测后游戏上下文已失效，不注入')
            if self._inflight is not None:
                raise RuntimeError('前次JS终态未确认，不注入新实例')
            generation = self._generation
            sid = self.session_id or uuid.uuid4().hex
            source=Path(__file__).with_name('plugin_runtime.js').read_text(encoding='utf-8')
            expression = f'''(() => {{
{source}
const id = {json.dumps(sid)};
if (globalThis.__e0e1PluginRuntime) return {{resident_id:globalThis.__e0e1PluginRuntime.id,capabilities:['lazy-v1']}};
globalThis.__e0e1PluginRuntime=createPluginRuntime(globalThis,id);
return {{resident_id:id,capabilities:['lazy-v1']}};
}})()'''
            receipt = await self._evaluate(expression, self.context_id, timeout_ms=5000)
            if generation != self._generation:
                raise RuntimeError('注入时游戏上下文发生变化，回执已丢弃')
            if not isinstance(receipt, dict) or receipt.get('resident_id') != sid:
                raise RuntimeError('自动注入回执不匹配')
            self.session_id = sid
            self._owned_ids.add(sid)
            return sid

    async def _prepare_features(self,names):
        from .lazy_runtime import factory_source
        async with self._lazy_lock:
            for name in names:
                key=(self._generation,self.context_id,self.session_id,name)
                if key in self._lazy_registered:continue
                if not self.connected or self.context_id is None or not self.session_id:
                    raise RuntimeError('游戏会话未就绪，无法加载功能脚本')
                sid=self.session_id;context=self.context_id;generation=self._generation
                source=factory_source(name)
                expression=('(()=>{const r=globalThis.__e0e1PluginRuntime;if(!r||r.id!=='
                    +json.dumps(sid)+')return false;r.register('+json.dumps(name)+','+source+');return true;})()')
                receipt=await self._evaluate(expression,context,timeout_ms=5000)
                if generation!=self._generation or context!=self.context_id or sid!=self.session_id:
                    raise RuntimeError('加载功能时游戏会话发生变化')
                if receipt is not True:raise RuntimeError('功能脚本注册未确认：'+name)
                self._lazy_registered.add(key)
                LOG.info('已按需注入功能脚本：%s',name)

    QUALITY_NAMES = {1: '白', 2: '蓝', 3: '紫', 4: '橙', 5: '红', 6: '黑金', 7: '幻彩', 8: '轮回'}
    TYPE_NAMES = {1: '贪·心', 2: '嗔·心', 3: '痴·心', 4: '贪·凡', 5: '嗔·凡', 6: '痴·凡',
                  7: '法器·自我', 8: '法器·善', 9: '法器·恶'}

    @classmethod
    def _op_brief(cls, op, payload) -> str:
        """把请求参数压成一眼能读的几个字，别把整包 JSON 打进日志。"""
        payload = payload or {}
        if op == 'desire_compose_once':
            return (('一键放入·' if payload.get('direct') else '')
                    + f"{cls.TYPE_NAMES.get(int(payload.get('type') or 0), '?')}·"
                    f"{cls.QUALITY_NAMES.get(int(payload.get('quality') or 0), '?')}")
        return ''

    @classmethod
    def _result_brief(cls, op, value) -> str:
        if not isinstance(value, dict):
            return ''
        if op == 'desire_compose_once':
            if value.get('success') is True:
                return '合成成功'
            if value.get('success') is False:
                return '合成失败'
            return '结果不明'
        if op == 'desire_bag_stats':
            return f"可合成分组 {len(value.get('groups') or [])} 项"
        if value.get('confirmed') is True:
            return '已确认'
        return ''

    # 对局中每秒轮询一次的进度查询，逐条记录只会淹没日志；失败仍照常报错。
    POLL_OPS = frozenset({'routine_boss_poll', 'routine_gate_poll', 'routine_pve_poll'})

    async def call(self, op, payload=None):
        async with self._lock:
            if self._inflight is not None:
                raise ExecutionUncertain('上一条命令终态未经确认，禁止发送新命令')
            if not self.session_id or self.context_id is None or not self.connected:
                raise RuntimeError('当前游戏会话尚未注入或已经失效')
            generation = self._generation
            # 每次动作先核对实际目标；只读探针可以重试，用户动作绝不重发。
            if await self._appid() != self.TARGET_APPID:
                self.invalidate()
                raise RuntimeError('实际目标已变化，不执行插件命令')
            if generation != self._generation or self.context_id is None or self.session_id is None:
                raise RuntimeError('目标检查期间游戏上下文已失效，未发送操作')
            from .lazy_runtime import operation_features
            await self._prepare_features(operation_features(op,payload))
            expression = ('globalThis.__e0e1PluginRuntime && (globalThis.__e0e1PluginRuntime.id === '
                          + json.dumps(self.session_id) + ' ? globalThis.__e0e1PluginRuntime.dispatch('
                          + json.dumps(op) + ', ' + json.dumps(payload or {}, ensure_ascii=False, allow_nan=False)
                          + ') : {status:"uncertain", message:"会话身份已改变"})')
            # 开始只在排查卡死时有用，放到 debug；完成那行带上结果，一次操作一行日志。
            if op not in self.POLL_OPS:
                LOG.debug('UI操作开始：%s %s',op,{k:v for k,v in (payload or {}).items() if k not in ('snapshot','fallback')} if op in ('routine_boss_train','routine_gate_train') else payload or {})
            self._inflight = {'id': self.session_id, 'context': self.context_id}
            # 盗掠扫描包含多轮列表刷新，与战斗同属长操作。
            # 三尸合成要等 spine 动画 + 确认框 + 奖励弹窗，30 秒会被误判成超时。
            if op in ('tomb_raid','tomb_fill','tomb_targets','arena_challenge','free_summon'):
                timeout=150000
            # 日常扩展节点的单次操作可能连着扫荡/挑战很多轮，按长操作处理。
            elif op in ('routine_boss_prepare','routine_boss_wear','routine_boss_train','routine_boss_poll','routine_gate_train','routine_gate_poll',
                        'routine_pve_start','routine_pve_poll','routine_pve_reward','five_prison_run','black_fog_run','tomb_quick_run','cross_arena_run','ghost_gate_run',
                        'legion_bargain_act','market_buy','privilege_claim','market_refresh','market_lucky','market_week_free',
                        'legion_sign','legion_salary','legion_shipping','legion_free_shop','cross_arena_members','cross_arena_sign_up'):
                timeout=150000
            elif op in ('desire_compose_once','desire_compose_open','desire_compose_close','pet_fodder_merge','pet_hatch_claim'):
                timeout=60000
            else:
                timeout=30000
            job = asyncio.create_task(self._evaluate(expression, self.context_id, timeout_ms=timeout))
            cancelled = False
            try:
                try:
                    receipt = await asyncio.shield(job)
                except asyncio.CancelledError:
                    cancelled = True
                    receipt = await asyncio.shield(job)
                if generation != self._generation:
                    raise ExecutionUncertain('旧游戏上下文回执已失效，不应用到新会话')
                if not isinstance(receipt, dict):
                    raise ExecutionUncertain('插件回执缺失，不重复命令')
                diagnostics = receipt.get('ui_diagnostics')
                if isinstance(diagnostics, list):
                    for detail in diagnostics[:32]:
                        if isinstance(detail, str):
                            LOG.info('UI诊断：%s，%s', op, detail[:1000])
                status = receipt.get('status')
                if status in ('ok', 'unavailable', 'rejected'):
                    self._inflight = None
                if status in ('unavailable', 'rejected'):
                    if receipt.get('recovered_home') is True:
                        LOG.warning('UI导航异常已返回大厅：%s，%s',op,receipt.get('message'))
                        error = ListTimeoutError if receipt.get('list_timeout') is True else TaskDeferredError
                        raise error(receipt.get('message', '导航已恢复，本轮延后'))
                    LOG.error('UI操作未获准：%s，%s',op,receipt.get('message'))
                    raise RetryableTaskError(receipt.get('message', '操作未获准'))
                if status != 'ok':
                    LOG.error('UI操作结果未知：%s，%s',op,receipt.get('message'))
                    raise ExecutionUncertain(receipt.get('message', '操作结果未知'))
                if cancelled:
                    raise asyncio.CancelledError
                # 只读查询不进操作日志：它不产生副作用，按秒刷时只会淹没真正的信息。
                if op not in self.POLL_OPS and op not in ('inspect','capture','quote','player_information','configure','identity',
                              'desire_bag_stats','desire_compose_probe'):
                    LOG.info('UI操作：%s %s → %s',op,self._op_brief(op,payload),self._result_brief(op,receipt.get('value')))
                return receipt.get('value')
            except (RuntimeError, asyncio.TimeoutError) as exc:
                LOG.error('UI命令错误：%s，%s',op,exc)
                if isinstance(exc, (ExecutionUncertain, RetryableTaskError)):
                    raise
                raise ExecutionUncertain(f'命令已发出但未确认：{exc}') from exc

    async def wait_idle(self):
        """只读等在途JS终态，不把CDP超时当作JS取消；未确认前不关服务。"""
        while self._inflight:
            pending = self._inflight
            if not self.cdp.is_connected() and self.port:
                # 只重连读取终态，不重放用户命令。
                try:
                    await self.cdp.connect(f'ws://127.0.0.1:{self.port}', timeout_ms=1000)
                    self.connected = True
                    await self.cdp.send('Runtime.enable',timeout_ms=1000)
                except Exception:
                    await asyncio.sleep(0.2)
                    continue
            expression = ('(() => {const r=globalThis.__e0e1PluginRuntime; const g=globalThis.__e0e1EnergyGuard;'
                          'return !r ? {gone:true} : {id:r.id,pending:!!(r.pending || g && (g.pending || g.action_pending || g.callback_count))};})()')
            try:
                state = await self._evaluate(expression, pending['context'], timeout_ms=1000)
                if isinstance(state, dict) and (state.get('gone') or state.get('id') == pending['id'] and state.get('pending') is False):
                    self._inflight = None
                    return
            except ContextDestroyed:
                if self._inflight is pending:
                    self._inflight = None
                return
            except (RuntimeError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(0.2)

    async def perf_start(self):
        path = Path(__file__).resolve().parents[2] / 'tools/js/runtime_perf_probe.js'
        source = path.read_text(encoding='utf-8-sig')
        return await self._evaluate('(async()=>{'+source+';return true;})()', self.context_id, timeout_ms=10000)

    async def perf_snapshot(self):
        return await self._evaluate('globalThis.e0e1Perf ? globalThis.e0e1Perf.snapshot() : null', self.context_id)

    async def perf_stop(self):
        return await self._evaluate('globalThis.e0e1Perf ? globalThis.e0e1Perf.stop() : null', self.context_id)

    # ── 摸金地图：注入 tools/js 里已核对的脚本，并调用它们暴露的函数 ──
    TREASURE_SCRIPTS = ("treasure_map_dump.js", "treasure_map_overlay.js")

    async def treasure_inject(self):
        folder = Path(__file__).resolve().parents[2] / "tools" / "js"
        for name in self.TREASURE_SCRIPTS[:1]:
            source = folder.joinpath(name).read_text(encoding="utf-8")
            await self._evaluate(f"(async () => {{\n{source}\n}})()", self.context_id, timeout_ms=20000)
        return True

    async def treasure_dump(self):
        return await self._evaluate(
            '(() => {const fn = globalThis.dumpTreasureMap; '
            'return typeof fn === "function" ? fn() : null;})()', self.context_id, timeout_ms=20000)

    async def treasure_overlay(self, on: bool):
        if on:
            source=(Path(__file__).resolve().parents[2]/'tools/js/treasure_map_overlay.js').read_text(encoding='utf-8')
            return await self._evaluate('(async()=>{if(typeof globalThis.treasureMapOverlayOn!=="function"){'+source+
                '\n}return String(globalThis.treasureMapOverlayOn());})()',self.context_id,timeout_ms=20000)
        name = "treasureMapOverlayOn" if on else "treasureMapOverlayOff"
        return await self._evaluate(
            f'(() => {{const g = globalThis; return typeof g.{name} === "function" ? String(g.{name}()) : "摸金脚本尚未注入";}})()',
            self.context_id, timeout_ms=20000)

    async def treasure_status(self):
        return await self._evaluate(
            '(() => {const g = globalThis; return typeof g.treasureMapOverlayStatus === "function" '
            '? g.treasureMapOverlayStatus() : "摸金脚本尚未注入";})()', self.context_id, timeout_ms=10000)

    # ── 伤害曲线：持久注入 tools/js 里的采集脚本，并调用它暴露的函数 ──
    DAMAGE_SCRIPT = "damage_curve_probe.js"

    def _damage_script(self) -> dict:
        path = Path(__file__).resolve().parents[2] / "tools" / "js" / self.DAMAGE_SCRIPT
        return {
            "id": hashlib.sha1(str(path.resolve()).casefold().encode("utf-8")).hexdigest(),
            "name": path.stem,
            "path": str(path.resolve()),
        }

    async def damage_inject(self):
        """持久注入（每个新 document 自动重注）+ 立即在当前页启用。

        走的是 tools/cdp_inject.py --toggle 同一条路径，脚本自己每 500ms 找战斗 World 重挂，
        所以进战斗后即使 JS 上下文被重建也能重新采上。
        """
        bridge = _CdpBridge(self.cdp)
        result = await enable_runtime_js_file(bridge, self._damage_script())
        self._damage_persistent = result.get("persistent_identifier") or ""
        return result

    async def damage_stop(self):
        """取消长期脚本并清理后续页面的自动注册。"""
        bridge = _CdpBridge(self.cdp)
        result = await disable_runtime_js_file(bridge, self._damage_script(),
                                               persistent_identifier=self._damage_persistent)
        if not result.get('ok', False) or result.get('enabled'):
            raise RuntimeError(result.get('message') or '伤害采集停止未确认')
        self._damage_persistent = ""
        return result

    async def auction_call(self, op, payload=None, *, kind='war'):
        from .build_info import current as current_build
        if op not in ('status', 'prepare', 'arm', 'stop'):
            raise ValueError('未知拍卖助手操作')
        if kind not in ('war','theater'):
            raise ValueError('未知拍卖类型')
        if current_build().is_release and kind != 'theater':
            raise RuntimeError("发行版不开放拍卖助手")
        if not self.connected or self.context_id is None:
            return None
        source=Path(__file__).with_name('auction_runtime.js').read_text(encoding='utf-8')
        expression='(async()=>{'+source+'\ntry{return await auctionCommand(globalThis,'+json.dumps(op)+','+json.dumps((payload or {}).get('keys',[]))+','+json.dumps(kind)+');}catch(e){return {error:String(e.message||e)};}})()'
        result=await self._evaluate(expression,self.context_id,timeout_ms=4000)
        if isinstance(result,dict) and result.get('error'):raise RuntimeError(result['error'])
        return result

    async def legion_read(self,legion_id=None):
        if not self.connected or self.context_id is None:return None
        source=Path(__file__).with_name('legion_runtime.js').read_text(encoding='utf-8-sig')
        expression='(async()=>{'+source+'\ntry{return await readLegionPerspective(globalThis,'+json.dumps(legion_id)+');}catch(e){return {error:String(e.message||e)};}})()'
        result=await self._evaluate(expression,self.context_id,timeout_ms=8000 if legion_id is not None else 1000)
        if isinstance(result,dict) and result.get('error'):raise RuntimeError(result['error'])
        return result

    async def friend_simulation(self, op, **args):
        session = self.session_id
        context = self.context_id
        if not self.connected or not session or context is None:
            raise ContextDestroyed('微信游戏会话未就绪')
        await self._prepare_features(['friend_simulation'])
        payload = json.dumps(dict(op=op, **args), ensure_ascii=True, allow_nan=False)
        expression = """(async (session, args) => {
          const resident = globalThis.__e0e1PluginRuntime;
          if (!resident || resident.stopped || resident.id !== session)
            return {error:'游戏会话已变化，请重新打开好友列表'};
          try {
            const simulate = await resident.ensure('friend_simulation');
            return {value:await simulate(args)};
          } catch (error) { return {error:String(error.message || error)}; }
        })(""" + json.dumps(session) + ',' + payload + ')'
        result = await self._evaluate(expression, context, timeout_ms=10000)
        if session != self.session_id or context != self.context_id:
            raise ContextDestroyed('游戏会话已变化，请重新打开好友列表')
        if not isinstance(result, dict) or 'value' not in result:
            raise RuntimeError((result or {}).get('error') or '微信模拟操作未返回结果')
        return result['value']

    async def legion_bargain_read(self):
        """砍一刀盘点：只读游戏内已有的砍价记录和本阴司名单，不发请求。"""
        if not self.connected or self.context_id is None:
            raise RuntimeError('游戏未连接')
        source=Path(__file__).with_name('legion_runtime.js').read_text(encoding='utf-8-sig')
        expression='(async()=>{'+source+'\ntry{return await readLegionBargain(globalThis);}catch(e){return {error:String(e.message||e)};}})()'
        result=await self._evaluate(expression,self.context_id,timeout_ms=3000)
        if isinstance(result,dict) and result.get('error'):raise RuntimeError(result['error'])
        return result

    async def legion_boss_read(self):
        if not self.connected or self.context_id is None:
            raise RuntimeError('游戏未连接')
        source=Path(__file__).with_name('legion_boss_runtime.js').read_text(encoding='utf-8')
        expression='(async()=>{'+source+'\ntry{return await readLegionCrossBoss(globalThis);}catch(e){return {error:String(e.message||e)};}})()'
        result=await self._evaluate(expression,self.context_id,timeout_ms=30000)
        if isinstance(result,dict) and result.get('error'):raise RuntimeError(result['error'])
        return result

    async def legion_scan_call(self, op, value=None):
        raise RuntimeError('已停用阴司扫描和批量资料查询')

    async def memory_snapshot(self):
        from .runtime_memory import HEALTH_EXPRESSION
        out={}
        try:out['plugins']=await self._evaluate(HEALTH_EXPRESSION,self.context_id,timeout_ms=1000)
        except Exception as exc:out['pluginsUnavailable']=type(exc).__name__
        if getattr(self,'_heap_api_unavailable_context',None)!=self.context_id:
            try:
                reply=await self.cdp.send('Runtime.getHeapUsage',timeout_ms=1000)
                usage=reply.get('result',{})
                if 'usedSize' in usage:
                    out['heap']={k:usage[k] for k in ('usedSize','totalSize','embedderHeapUsedSize','backingStorageSize') if k in usage}
                else:
                    self._heap_api_unavailable_context=self.context_id
                    out['heapUnavailable']='unsupported'
            except RuntimeError:
                self._heap_api_unavailable_context=self.context_id
                out['heapUnavailable']='unsupported'
            except Exception as exc:out['heapUnavailable']=type(exc).__name__
        else:out['heapUnavailable']='unsupported'
        return out

    async def battle_assist_status(self):
        return await self._evaluate(
            'globalThis.__e0e1BattleAssist ? globalThis.__e0e1BattleAssist.pveStatus() : null',
            self.context_id, timeout_ms=2000)

    async def talisman_log(self, cursor=0):
        # 只读：按序号取新记录，不清空，超时重取也不会丢。
        return await self._evaluate(
            '(() => {const l = globalThis.__e0e1TalismanLog; return l ? l.items.filter(x => x.seq > '
            + str(int(cursor)) + ') : [];})()', self.context_id, timeout_ms=2000)

    async def stage_log(self, cursor=0):
        # 只读：按序号分批取自动推关的新记录，不清空，超时重取也不会丢。
        return await self._evaluate(
            '(() => {const l = globalThis.__e0e1StageLog; return l ? l.items.filter(x => x.seq > '
            + str(int(cursor)) + ').slice(0, 200) : [];})()', self.context_id, timeout_ms=2000)

    async def battle_assist_timing(self):
        return await self._evaluate(
            'globalThis.__e0e1BattleAssist ? globalThis.__e0e1BattleAssist.timingPreview() : []',
            self.context_id, timeout_ms=2000)

    async def damage_status(self):
        return await self._evaluate(
            '(() => {const g = globalThis; return typeof g.damageCurveStatus === "function" '
            '? g.damageCurveStatus() : "采集脚本尚未注入";})()', self.context_id, timeout_ms=10000)

    async def damage_snapshot(self, cursor=None):
        return await self._evaluate(
            '(() => {const g = globalThis; return typeof g.damageCurveJson === "function" '
            '? g.damageCurveJson('+json.dumps(cursor,ensure_ascii=True)+') : null;})()', self.context_id, timeout_ms=30000)

    async def damage_debug(self):
        return await self._evaluate(
            '(() => {const g = globalThis; return typeof g.damageCurveDebug === "function" '
            '? g.damageCurveDebug() : null;})()', self.context_id, timeout_ms=10000)

    # ── 血月战场：注入 tools/js 里的只读/正常操作脚本，并调用它暴露的函数 ──
    SEASON_SCRIPTS = ("season_bloodmoon.js",)

    async def season_inject(self):
        folder = Path(__file__).resolve().parents[2] / "tools" / "js"
        for name in self.SEASON_SCRIPTS:
            source = folder.joinpath(name).read_text(encoding="utf-8")
            await self._evaluate(f"(async () => {{\n{source}\n}})()", self.context_id, timeout_ms=20000)
        return True

    async def season_call(self, name: str, payload: dict | None = None):
        """调用血月脚本里的函数；脚本没注入时返回统一的不可用回执。"""
        args = json.dumps(payload or {}, ensure_ascii=False, allow_nan=False)
        return await self._evaluate(
            '(() => {const a = globalThis.e0e1Season; if (!a || typeof a.' + name + ' !== "function") '
            'return {ok:false, status:"unavailable", message:"血月脚本尚未注入"}; '
            'return a.' + name + '(' + args + ');})()', self.context_id, timeout_ms=30000)

    # ── 血月整场录制：只读录制脚本，缺失（首次或上下文重建）时现注入 ──
    SEASON_RECORDER_SCRIPT = "season_recorder.js"

    async def season_record(self, op: str, payload: dict | None = None):
        if op not in ('configure', 'status', 'pull', 'stop'):
            raise ValueError('不支持的录制命令')
        args = json.dumps(payload or {}, ensure_ascii=False, allow_nan=False)
        call = ('(async () => {const a = globalThis.e0e1SeasonRecorder; if (!a) return null; '
                'return await a.' + op + '(' + args + ');})()')
        result = await self._evaluate(call, self.context_id, timeout_ms=30000)
        if result is None:
            source = (Path(__file__).resolve().parents[2] / "tools" / "js" / self.SEASON_RECORDER_SCRIPT).read_text(encoding="utf-8")
            await self._evaluate(f"(async () => {{\n{source}\n}})()", self.context_id, timeout_ms=20000)
            result = await self._evaluate(call, self.context_id, timeout_ms=30000)
        return result

    async def damage_reset(self):
        return await self._evaluate(
            '(() => {const g = globalThis; return typeof g.damageCurveReset === "function" '
            '? String(g.damageCurveReset()) : "采集脚本尚未注入";})()', self.context_id, timeout_ms=10000)

    async def automation_overlay(self, payload):
        # Only an active overlay needs its factory. Off messages never load it.
        if not self.connected or not self.session_id or self.context_id is None:return None
        if payload.get('active'):await self._prepare_features(['automation_overlay'])
        expression=("(async()=>{const r=globalThis.__e0e1PluginRuntime;if(!r||r.id!=="+json.dumps(self.session_id)+")return null;"
            "let o=globalThis.__e0e1AutomationOverlay;if(!o&&"+json.dumps(bool(payload.get('active')))+")o=await r.ensure('automation_overlay');"
            "if(!o)return null;const before=o.snapshot();await o.update("+json.dumps(payload,ensure_ascii=False)+");return before;})()")
        return await self._evaluate(expression,self.context_id,timeout_ms=3000)

    async def optional_controls(self, config):
        if not self.connected or self.context_id is None:return
        if battle_assist_active(config['battle_assist']):await self._prepare_features(['battle_assist'])
        expression=('(async()=>{const r=globalThis.__e0e1PluginRuntime;if(!r||r.id!=='
            +json.dumps(self.session_id)+')return false;await r.configure('+json.dumps(config)+');return true;})()')
        await self._evaluate(expression,self.context_id,timeout_ms=5000)

    async def wechat_reconnect_status(self, enabled):
        if not self.connected or self.context_id is None:
            return None
        # Poll with a tiny expression; reload only when the hook is absent/replaced.
        if enabled:
            status = await self._evaluate(
                '(()=>{const s=globalThis.__e0e1WechatReconnect;'
                'return s&&s.owner.showModal===s.wrapper?'
                '{kicked:!!s.event,event:s.event,restarted:s.restarted}:null;})()',
                self.context_id, timeout_ms=2000)
            if isinstance(status, dict):return status
        source = Path(__file__).with_name('wechat_reconnect.js').read_text(encoding='utf-8')
        expression = '(async()=>{' + source + '\nreturn await configureWechatReconnect(globalThis,' + ('true' if enabled else 'false') + ');})()'
        return await self._evaluate(expression, self.context_id, timeout_ms=2000)

    async def dismiss_startup(self):
        await self._prepare_features(['startup'])
        return await self._evaluate("(async()=>{const r=globalThis.__e0e1PluginRuntime;return (await r.ensure('startup'))();})()",self.context_id,timeout_ms=2000)

    async def season_capture(self):
        return await self.season_insight('capture_status')

    async def season_insight(self, op, args=None):
        if op not in ('open_view','history','ranks','reports','replay','replay_status','statistics','legion_roster','guard_count','live_roster','match_legions','passive','capture_status'):
            raise ValueError('未知血月数据操作')
        cid = self.context_id
        timeout = 3000 if op in ('live_roster','match_legions','passive','capture_status') else 15000
        if not hasattr(self, '_insight_source'):
            source = Path(__file__).with_name('season_insight_runtime.js').read_text(encoding='utf-8')
            self._insight_source = source
            self._insight_version = hashlib.sha256(source.encode()).hexdigest()
        version = json.dumps(self._insight_version)
        call = 'reader(globalThis,'+json.dumps(op)+','+json.dumps(args or {},ensure_ascii=False,allow_nan=False)+')'
        if op == 'capture_status':
            call = """(async()=>{
              const status=await reader(globalThis,'passive',{});
              let match=null,matchError;
              try{match=await reader(globalThis,'match_legions',{});}catch(e){matchError=String(e);}
              try{return {status,match,matchError,roster:await reader(globalThis,'live_roster',{})};}
              catch(e){return {status,match,matchError,error:String(e)};}
            })()"""
        if getattr(self, '_insight_context', None) == cid:
            probe = ('(()=>{const reader=globalThis.__e0e1InsightReader;return typeof reader==="function"'
                     '&&reader.version==='+version+'?'+call+':{__readerMissing:true};})()')
            result = await self._evaluate(probe,cid,timeout_ms=timeout)
            if result != {'__readerMissing': True}:
                return result
            if cid != self.context_id:
                raise RuntimeError('游戏上下文已变化')
        expression = ('(()=>{'+self._insight_source+'\nconst reader=seasonInsight;reader.version='+version+
                      ';globalThis.__e0e1InsightReader=reader;return '+call+';})()')
        result = await self._evaluate(expression,cid,timeout_ms=timeout)
        self._insight_context = cid
        return result

    async def flag_upgrade_read(self):
        if not self.connected or self.context_id is None:
            raise RuntimeError('游戏尚未连接')
        source = Path(__file__).with_name('flag_upgrade_runtime.js').read_text(encoding='utf-8')
        return await self._evaluate('(async()=>{' + source +
            '\nreturn await readFlagUpgrade(globalThis);})()', self.context_id, timeout_ms=15000)

    async def graphics_lost(self):
        """绘图环境是否已丢失；游戏引擎未就绪时返回 None。"""
        if not self.connected or self.context_id is None:
            return None
        from .graphics_recovery import LOST_EXPRESSION
        return await self._evaluate(LOST_EXPRESSION, self.context_id, timeout_ms=2000)

    async def game_disconnected(self):
        """只读：游戏是否已放弃重连且服务器可以访问；顶号、停服等一律不算。"""
        if self.context_id is None:
            return None
        from .connection_recovery import DISCONNECTED_EXPRESSION
        return await self._evaluate(DISCONNECTED_EXPRESSION, self.context_id, timeout_ms=6000)

    async def restart_in_game(self):
        """请求微信在原窗口里重启小游戏；True 只表示已受理，是否重启成功看会话是否变化。"""
        if not self.connected or self.context_id is None:
            return False
        from .graphics_recovery import RESTART_EXPRESSION
        return await self._evaluate(RESTART_EXPRESSION, self.context_id, timeout_ms=2000) is True

    async def wechat_restart_after_kick(self, event):
        if not self.connected or self.context_id is None:
            return False
        if sys.platform != 'win32':
            # 重开游戏要点微信控件（Win32/UIA），Mac 上暂不支持，交给玩家手动重开。
            return False
        from .wechat_launch import prepare_wechat_game, reopen_wechat_game
        prepared=await prepare_wechat_game()
        source = Path(__file__).with_name('wechat_reconnect.js').read_text(encoding='utf-8')
        accepted = await self._evaluate('(async()=>{' + source + '\nreturn restartWechatAfterKick(globalThis,' + json.dumps(event) + ',"wechat-recent");})()', self.context_id, timeout_ms=2000)
        if accepted is not True:
            return False
        # Native exit destroys CDP; the external launch does not use that connection.
        await reopen_wechat_game(before_open=getattr(self,'before_wechat_reopen',None),prepared=prepared)
        callback = getattr(self, 'on_wechat_reopened', None)
        if callback is not None:
            callback()
        return True

    async def close(self):
        self.connected = False
        self.invalidate()
        task = getattr(self.cdp, 'reconnect_task', None)
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.cdp.close()
