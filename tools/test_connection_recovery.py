"""断线恢复：只认网络断线、只在托管时重启、失败后保持暂停并通知。"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from package.daily_tasks.scheduler import ListTimeoutError, TaskDeferredError  # noqa: E402
from package.plugin_manager import automation as automation_module  # noqa: E402
from package.plugin_manager import runtime as runtime_module  # noqa: E402
from package.plugin_manager.connection_recovery import DISCONNECTED_EXPRESSION, ConnectionRecovery  # noqa: E402
from tools.test_graphics_recovery import app, hosted, speed_up  # noqa: E402,F401


@pytest.mark.skipif(not shutil.which('node'), reason='需要 node')
def test_expression_only_accepts_network_loss_with_reachable_server():
    script = """const run=g=>new Function('globalThis','return '+process.argv[1])(g);
const make=(reach=true)=>{const cbs=[],urls=[];const ins={alive:true,isAlive(){return this.alive;},onClose:f=>cbs.push(f),
 wsDelegate:{socket:{_url:'wss://game.example/agent'}}};
 return {g:{ROLE:{id:1},System:{import:async()=>({NetworkManager:{ins}})},wx:{request:o=>{urls.push(o.url);reach?o.success():o.fail();}}},ins,urls,
  close:d=>{ins.alive=false;cbs.forEach(f=>f({data:d}));},hooks:()=>cbs.length};};
(async()=>{const out={};
 for(const [name,data,reach] of [['timeout',{code:-2,error:'connect timeout'},true],['network_down',{code:-2},false],
   ['kick',{code:-1,error:'other login'},true],['closed',undefined,true]]){
  const t=make(reach),first=await run(t.g);await run(t.g);t.close(data);out[name]=[first,await run(t.g),t.hooks(),t.urls];}
 const back=make();await run(back.g);back.close({code:-2});back.ins.alive=true;out.back=await run(back.g);
 out.login=await run({ROLE:{},System:{}});
 console.log(JSON.stringify(out));})();"""
    out = json.loads(subprocess.run(['node', '-e', script, DISCONNECTED_EXPRESSION],
                                    capture_output=True, text=True, check=True, timeout=20).stdout)
    assert out['timeout'] == [False, True, 1, ['https://game.example/']]
    assert out['network_down'][1] is None, '网络没恢复时重启也登录不了，继续等'
    assert out['kick'][:2] == [False, None] and not out['kick'][3], '别处登录不能顶回去'
    assert out['closed'][1] is None
    assert out['back'] is False and out['login'] is None


async def disconnected(tmp_path, restart):
    c, service, transport = await hosted(tmp_path)

    async def lost():
        return True
    transport.restart_in_game = restart
    c.connection_recovery = ConnectionRecovery(lost, c._restart_disconnected)
    return c, service, transport


async def confirm(c, times=6):
    for _ in range(times):
        c.connection_recovery.next_check = 0
        await c._check_connection()


def test_paused_daily_resumes_after_disconnect_restart(app, tmp_path):  # noqa: F811
    async def run():
        async def restart():
            transport.session_id = 'new-session'
            service.update(miniapp_epoch=2)
            return True
        c, service, transport = await disconnected(tmp_path, restart)
        c.state.blocked, c.state.blocked_session = '列表请求未结束', c.state.installed
        await confirm(c, 5)
        assert c.automation.running, '确认期内不重启'
        await confirm(c, 1)
        for _ in range(4):
            await c.poll()
        assert c.state.installed == 'new-session'
        assert not c.state.blocked and c.automation.running
    asyncio.run(run())


def test_failed_restart_stays_paused_and_notifies(app, tmp_path, monkeypatch):  # noqa: F811
    async def run():
        seen = []
        monkeypatch.setattr(runtime_module, 'notify', lambda *args: seen.append(args))

        async def restart():
            return False
        c, _service, _transport = await disconnected(tmp_path, restart)
        speed_up(c)
        await confirm(c)
        assert '手动' in c.state.blocked and not c.automation.running
        assert len(seen) == 1
    asyncio.run(run())


def test_manual_play_is_never_restarted(app, tmp_path):  # noqa: F811
    async def run():
        calls = []

        async def restart():
            calls.append(1)
            return True
        c, _service, _transport = await disconnected(tmp_path, restart)
        c.automation.set_automation(False)
        await confirm(c, 10)
        assert not calls
    asyncio.run(run())


def test_unattended_pause_sends_notification(app, tmp_path, monkeypatch):  # noqa: F811
    async def run():
        seen = []
        monkeypatch.setattr(automation_module, 'notify', lambda *args: seen.append(args))
        c, _service, _transport = await hosted(tmp_path)

        class Broken:
            async def run(self, *_args, **_kw):
                raise RuntimeError('连续3次没有读到')
        c.automation._handlers['energy'] = Broken()
        c.automation.begin('energy')
        await c.wait_operation()
        assert c.state.blocked and seen == [('遗弃之地日常已暂停', '连续3次没有读到')]
    asyncio.run(run())


@pytest.mark.parametrize('flag', [True, False])
def test_transport_marks_only_list_timeouts(flag):
    from package.plugin_manager.transport import PluginTransport
    from tools.test_plugin_runtime import FakeCdp

    async def run():
        transport = PluginTransport(cdp=FakeCdp())
        await transport.connect(62000)
        await transport.probe()
        transport.session_id = 'injected'
        await transport.install()
        receipt = {'status': 'unavailable', 'recovered_home': True, 'message': '延后'}
        original = transport._evaluate

        async def evaluate(expression, *args, **kw):
            if '.dispatch(' in expression:
                return {**receipt, **({'list_timeout': True} if flag else {})}
            return await original(expression, *args, **kw)
        async def prepared(_names):
            pass
        transport._evaluate, transport._prepare_features = evaluate, prepared
        with pytest.raises(TaskDeferredError) as error:
            await transport.call('tomb_targets', {})
        assert isinstance(error.value, ListTimeoutError) is flag
        assert transport._inflight is None
    asyncio.run(run())
