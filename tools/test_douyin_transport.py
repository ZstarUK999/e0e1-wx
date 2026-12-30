"""No Douyin/WeChat execution; test cache integrity and mailbox identity."""
import asyncio
import json
import os
import time
import subprocess
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest

from package.plugin_manager.douyin import APPID, MARKER, DouyinCache, DouyinTransport, atomic_json
from package.plugin_manager.transport import ContextDestroyed


def cache_fixture(tmp_path):
    root = tmp_path / 'microGameCache'
    target = root / 'resource/packages' / APPID / '0.1.71/game.js'
    target.parent.mkdir(parents=True)
    original = b'var x=1;__tt_define__("game.js",(function(e,t){"use strict";globalThis.fixture=true;}));'
    target.write_bytes(original)
    cache = DouyinCache(tmp_path / 'settings', root)
    return cache, target, original


def live(cache, runtime='one', **patch):
    value = {'token': cache.token, 'build': cache.build, 'runtime': runtime, 'appid': APPID,
             'at': time.time()*1000, 'game': True, 'hall': True, 'resident': None, 'protocol':'static-v1'}
    value.update(patch)
    atomic_json(cache.mailbox('state'), value)


def test_cache_patch_idempotent_and_preserves_original(tmp_path):
    cache, target, original = cache_fixture(tmp_path)
    assert cache.prepare()
    assert MARKER in target.read_bytes()
    assert not cache.prepare()
    assert (cache.settings / '0.1.71.original.js').read_bytes() == original
    target.write_bytes(target.read_bytes()+b'changed')
    with pytest.raises(RuntimeError, match='已变化'):
        cache.prepare()


def test_cache_unsupported_shape_and_version_change(tmp_path):
    cache, target, original = cache_fixture(tmp_path)
    target.write_bytes(b'unsupported')
    with pytest.raises(RuntimeError, match='结构已变化'):
        cache.prepare()
    target.write_bytes(original)
    cache.prepare()
    new_target = target.parent.parent / '0.1.72/game.js'
    new_target.parent.mkdir()
    new_target.write_bytes(original)
    assert cache.prepare() and cache.version == '0.1.72'


def test_restore_requires_owned_patch_and_matching_original(tmp_path):
    cache, target, original = cache_fixture(tmp_path)
    cache.prepare()
    assert cache.restore() == [str(target)]
    assert target.read_bytes() == original
    assert cache.restore() == []
    cache.prepare()
    target.write_bytes(target.read_bytes()+b'foreign')
    with pytest.raises(RuntimeError, match='其他修改'):
        cache.restore()


def test_wrong_token_build_app_and_stale_heartbeat_rejected(tmp_path):
    cache, _, _ = cache_fixture(tmp_path)
    cache.prepare()
    for patch in ({'token': 'wrong'}, {'build': 'wrong'}, {'appid': 'other'}, {'at': 0}):
        live(cache, **patch)
        assert cache.status() is None
    live(cache)
    assert cache.status()['runtime'] == 'one'
    cache.mailbox('state').write_text('{partial', encoding='utf-8')
    assert cache.status()['runtime'] == 'one', 'partial heartbeat must not destroy a live session'


def sent_command(cache):
    paths = list(cache.user.glob('e0e1-plugin-command-*.json'))
    return json.loads(max(paths, key=lambda path: int(path.stem.rsplit('-', 1)[1])).read_text(encoding='utf-8'))


def test_each_command_uses_a_new_file_and_failed_write_keeps_the_sequence(tmp_path, monkeypatch):
    from package.plugin_manager import douyin as module
    monkeypatch.setattr(module, 'REPLACE_DELAYS', ())
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache, lastSequence=4)
        stale = cache.command_path('older', 9); atomic_json(stale, {})
        atomic_json(cache.mailbox('command'), {})
        transport = DouyinTransport(cache)
        await transport.connect()
        real, held, names = module.os.replace, set(), []
        def replace(src, dst):
            if Path(dst).name.startswith('e0e1-plugin-command'):
                names.append(Path(dst).name)
                if Path(dst) in held or len(names) == 1:
                    raise PermissionError(5, '拒绝访问')
            return real(src, dst)
        monkeypatch.setattr(module.os, 'replace', replace)
        with pytest.raises(PermissionError):
            await transport._rpc('ping')
        assert not stale.exists() and not cache.mailbox('command').exists()
        for value in (5, 6):
            job = asyncio.create_task(transport._rpc('ping'))
            await asyncio.sleep(.02)
            command = sent_command(cache)
            assert command['sequence'] == value
            held.add(cache.command_path('one', value))      # the game still has this one open
            live(cache, lastSequence=value)
            atomic_json(cache.mailbox('response'), {**{k: command[k] for k in ('token','runtime','id')}, 'ok': True, 'value': value})
            assert await asyncio.wait_for(job, 1) == value
        assert names == [f'e0e1-plugin-command-one-{n}.json' for n in (5, 5, 6)]
        # A rebuilt game starts counting again.
        live(cache, runtime='two', lastSequence=0)
        await transport.connect()
        with pytest.raises(asyncio.TimeoutError):
            await transport._rpc('ping', timeout_ms=30)
        assert sent_command(cache)['sequence'] == 1 and names[-1] == 'e0e1-plugin-command-two-1.json'
    asyncio.run(run())


def test_hidden_page_stall_keeps_session_but_visible_stall_does_not(tmp_path):
    cache, _, _ = cache_fixture(tmp_path)
    cache.prepare()
    late = time.time() * 1000 - 39000
    live(cache, at=late, phase='running', network={'frames_stopped': True})
    assert cache.status()['runtime'] == 'one'
    for patch in ({'network': {'frames_stopped': False}}, {'phase': 'stopped', 'network': {'frames_stopped': True}},
                  {'at': late - 30000, 'phase': 'running', 'network': {'frames_stopped': True}}):
        cache._last_status = None
        live(cache, **{'at': late, 'phase': 'running', **patch})
        assert cache.status() is None


def test_timeout_not_replayed_and_late_receipt_can_be_confirmed(tmp_path):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache)
        transport = DouyinTransport(cache)
        await transport.connect()
        with pytest.raises(asyncio.TimeoutError):
            await transport._rpc('ping', timeout_ms=50)
        command = sent_command(cache)
        with pytest.raises(RuntimeError, match='前次'):
            await transport._rpc('do-not-replay', timeout_ms=50)
        assert sent_command(cache)['id'] == command['id']
        atomic_json(cache.mailbox('response'), {**{key: command[key] for key in ('token','runtime','id')}, 'ok': True, 'value': 2})
        await transport.wait_idle()
        assert transport._pending_file is None
    asyncio.run(run())


def test_response_correlation_and_context_replacement(tmp_path):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache)
        transport = DouyinTransport(cache)
        await transport.connect()
        pending = {'token':cache.token,'runtime':'one','id':'request'}
        transport._pending_file = pending
        atomic_json(cache.mailbox('response'), {**pending,'id':'old','ok':True,'value':999})
        with pytest.raises(asyncio.TimeoutError):
            await transport._reply(pending, 30)
        live(cache, runtime='two')
        with pytest.raises(ContextDestroyed):
            await transport.wait_idle()
        assert transport._pending_file is None and transport.context_id is None
    asyncio.run(run())


def test_idle_wait_does_not_read_active_command_receipt(tmp_path, monkeypatch):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache)
        transport=DouyinTransport(cache)
        await transport.connect()
        reply_entered=asyncio.Event()
        readers=[]
        original=transport._reply

        async def track_reply(pending, timeout_ms=None):
            readers.append(pending['id'])
            reply_entered.set()
            return await original(pending, timeout_ms)

        monkeypatch.setattr(transport,'_reply',track_reply)
        command=asyncio.create_task(transport._rpc('ping'))
        await reply_entered.wait()
        waiter=asyncio.create_task(transport.wait_idle())
        await asyncio.sleep(0)
        assert not transport.poll_commands_ready()
        sent=sent_command(cache)
        atomic_json(cache.mailbox('response'),{
            **{key:sent[key] for key in ('token','runtime','id')},'ok':True,'value':2})
        assert await asyncio.wait_for(command,1)==2
        await asyncio.wait_for(waiter,1)
        assert readers==[sent['id']]
        assert transport.poll_commands_ready()
    asyncio.run(run())


def test_poll_recovers_timed_out_command_in_background(tmp_path):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache)
        transport=DouyinTransport(cache)
        await transport.connect()
        with pytest.raises(asyncio.TimeoutError):
            await transport._rpc('ping',timeout_ms=30)
        sent=sent_command(cache)
        assert not transport.poll_commands_ready()
        recovery=transport._idle_recovery
        assert not transport.poll_commands_ready()
        assert transport._idle_recovery is recovery
        atomic_json(cache.mailbox('response'),{
            **{key:sent[key] for key in ('token','runtime','id')},'ok':True,'value':2})
        await asyncio.wait_for(recovery,1)
        assert transport.poll_commands_ready()
        assert not list(cache.user.glob('e0e1-plugin-command-*')), 'a confirmed command file is removed'
    asyncio.run(run())


def test_selector_defers_services_until_choice(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from package.plugin_manager import app as assembly
    import package.plugin_manager.douyin as module
    app = QApplication.instance() or QApplication([])
    calls = []
    class Runtime:
        def __init__(self, window, **kwargs):
            calls.append(kwargs)
        def start(self):
            calls.append('started')
    monkeypatch.setattr(assembly.runtime_module, 'PluginRuntime', Runtime)
    instance = assembly.PluginApplication(tmp_path/'config.json', platform=None)
    window = instance._create_window()
    assert not calls
    assert set(window.platform_buttons) == {'wechat','douyin','androws'}
    window.platform_buttons['douyin'].click()
    assert isinstance(calls[0]['transport'], module.DouyinTransport)
    assert isinstance(calls[0]['service'], module.DouyinService)
    assert calls[1] == 'started'
    calls[0]['service'].player_id_changed.emit('456')
    assert window.bound_id_label.text() == '绑定ID：456'
    assert window.pages['player'].bound_id.text() == '绑定ID：456'
    window.close()
    app.processEvents()


def test_real_node_python_bridge_reuses_resident_and_damage_script(tmp_path):
    import shutil
    node = shutil.which('node')
    if not node:
        pytest.skip('Node not installed')
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare()
        cache.user.mkdir(parents=True, exist_ok=True)
        config = tmp_path / 'node-fixture.json'
        bridge = tmp_path / 'compiled-static-bridge.js'
        bridge.write_text(cache.compiled_source(),encoding='utf-8')
        atomic_json(config, {'token':cache.token, 'build':cache.build, 'user':str(cache.user), 'bridge':str(bridge), 'largeReply':True})
        child = subprocess.Popen([node, str(Path(__file__).with_name('douyin_bridge_fixture.cjs')), str(config)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for _ in range(100):
                if cache.status():
                    break
                await asyncio.sleep(.05)
            assert cache.status(), child.poll()
            assert cache.status()['player_id'] == '123'
            transport = DouyinTransport(cache)
            await transport.connect()
            assert await transport._rpc('ping') == 2
            # 真实静态桥中执行开屏清理；动态 eval/Function 均被禁用。
            startup = await transport.dismiss_startup()
            assert startup['ready'] is False
            assert startup['message'] == '确认大厅稳定'
            assert (await transport.legion_read('own'))['name']=='测试阴司'
            with pytest.raises(RuntimeError,match='仅支持读取本阴司'):
                await transport.legion_read('42')
            for op in ('player','players','search','player_details'):
                with pytest.raises(RuntimeError,match='已停用'):
                    await transport.legion_scan_call(op,'12000100')
            insight=await transport.season_insight('history')
            assert insight['rows'][0]['warId']=='fixture-war'
            # 血月排名只读被动截获的游戏回包；游戏里没打开过排名时明确报错，不主动请求。
            passive=await transport.season_insight('passive')
            assert passive['installed'] is True and passive['seq']==0
            with pytest.raises(Exception, match='插件不再主动请求'):
                await transport.season_insight('ranks',{'warId':'fixture-war'})
            result = await transport._rpc('damage-debug', timeout_ms=30000)
            assert result == {'text':'中文😀'*100000}
            for _ in range(30):
                if not cache.mailbox('response').exists():
                    break
                await asyncio.sleep(.05)
            assert not cache.mailbox('response').exists()

            assert (await transport.probe())['ready']
            sid = await transport.install()
            assert sid == transport.session_id
            assert await transport.call('configure', {}) is True
            enabled = await transport.damage_inject()
            assert enabled['enabled'] is True
            status = await transport.damage_status()
            assert status['running'] and status['hasCfg'] and status['hasBattleManager']
            packet=await transport.damage_snapshot()
            assert packet['recordingSchema']==1 and 'catalog' in packet
            delta=await transport.damage_snapshot(cursor=dict(stream=packet['stream'],includeCatalog=False,pair=packet['pvp']['instanceKey']))
            assert 'catalog' not in delta
            assert (await transport.damage_stop())['enabled'] is False
            assert (await transport.damage_status())['running'] is False
            assert await transport.call('stop') is True
            await transport.close()
        finally:
            child.terminate()
            child.communicate(timeout=5)
    asyncio.run(run())


def test_douyin_identity_signal_clears_on_disconnect_and_does_not_change_gate(tmp_path):
    from PySide6.QtWidgets import QApplication
    from package.plugin_manager.douyin import DouyinService
    app = QApplication.instance() or QApplication([])
    cache, _, _ = cache_fixture(tmp_path)
    cache.prepare()
    service = DouyinService(cache)
    ids=[]
    service.player_id_changed.connect(ids.append)
    live(cache, player_id='456')
    service._tick()
    service._tick()
    assert ids == ['456']
    live(cache, player_id='789')
    service._tick()
    assert ids == ['456','789']
    live(cache, at=0)
    service._tick()
    assert ids == ['456','789','']
    service.shutdown()
    app.processEvents()


def test_douyin_probe_renews_runtime_and_resident_bound_keepalive_lease(tmp_path):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare()
        live(cache, runtime='lease-runtime', resident='lease-resident')
        transport = DouyinTransport(cache)
        await transport.connect()
        transport.session_id='lease-resident'
        transport._owned_ids.add('lease-resident')
        await transport.probe()
        lease = json.loads(cache.mailbox('lease').read_text(encoding='utf-8'))
        assert lease['token'] == cache.token
        assert lease['runtime'] == 'lease-runtime'
        assert lease['resident'] == 'lease-resident'
        assert 0 <= time.time()*1000-lease['at'] < 2000
    asyncio.run(run())



def test_shutdown_detaches_waiter_without_replaying_command(tmp_path):
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare();live(cache, resident='owned')
        transport = DouyinTransport(cache)
        await transport.connect();transport.session_id='owned'
        job=asyncio.create_task(transport._rpc('season-call', {'name':'candidates'}, timeout_ms=30000))
        await asyncio.sleep(.01)
        command=sent_command(cache)
        transport.begin_shutdown()
        signal=json.loads(cache.mailbox('shutdown').read_text(encoding='utf-8'))
        assert signal['resident']=='owned' and signal['runtime']==transport.runtime
        transport.detach_for_shutdown()
        with pytest.raises(ContextDestroyed):
            await asyncio.wait_for(job,.5)
        assert transport._pending_file['id']==command['id']
        assert sent_command(cache)['id']==command['id']
        with pytest.raises(ContextDestroyed):
            await transport._rpc('ping')
    asyncio.run(run())



def test_overlay_control_bypasses_busy_file_command_lock_and_checks_identity(tmp_path):
    async def run():
        cache,_,_=cache_fixture(tmp_path);cache.prepare()
        live(cache,resident='resident',automation={'run_id':'run','stop_requested':True})
        transport=DouyinTransport(cache);await transport.connect()
        transport.session_id='resident'
        async with transport._file_lock:
            reply=await asyncio.wait_for(transport.automation_overlay({'run_id':'run','active':True}),.2)
        assert reply['stop_requested']
        command=json.loads(cache.mailbox('automation').read_text(encoding='utf-8'))
        assert command['resident']=='resident' and command['runtime']==transport.runtime
        live(cache,resident='other')
        assert await transport.automation_overlay({'active':False}) is None
    asyncio.run(run())


def test_chunked_reply_resumes_after_timeout_without_replaying(tmp_path):
    async def run():
        cache,_,_=cache_fixture(tmp_path);cache.prepare();live(cache)
        transport=DouyinTransport(cache);await transport.connect()
        pending={'id':'large','runtime':transport.runtime}
        transport._pending_file=pending
        payload={'token':cache.token,'runtime':transport.runtime,'id':'large','ok':True,'value':'中文😀'*20000}
        text=json.dumps(payload,ensure_ascii=False)
        def part(index,data,final):
            atomic_json(cache.mailbox('response'),{'token':cache.token,'runtime':transport.runtime,
                'id':'large','chunked':True,'index':index,'data':data,'final':final})
        part(0,text[:10000],False)
        with pytest.raises(asyncio.TimeoutError):
            await transport._reply(pending,30)
        assert len(pending['_reply_parts'])==1
        assert transport._pending_file is pending
        part(1,text[10000:],True)
        assert await transport._reply(pending,100)==payload['value']
        assert transport._pending_file is None
        assert '_reply_parts' not in pending
        assert json.loads(cache.mailbox('response-ack').read_text())['index']==1
    asyncio.run(run())


def test_atomic_json_waits_out_a_brief_windows_lock(tmp_path, monkeypatch):
    import asyncio, os as _os
    from package.plugin_manager import douyin as module
    target = tmp_path / 'command.json'
    real_replace = _os.replace
    started = time.monotonic()

    def locked_replace(src, dst):
        if time.monotonic() - started < .3:
            raise PermissionError(5, '拒绝访问')
        return real_replace(src, dst)

    monkeypatch.setattr(module.os, 'replace', locked_replace)
    asyncio.run(module.atomic_json_async(target, {'id': 'a'}))
    assert json.loads(target.read_text(encoding='utf-8')) == {'id': 'a'}
    started = time.monotonic()
    module.atomic_json(target, {'id': 'b'})
    assert json.loads(target.read_text(encoding='utf-8')) == {'id': 'b'}



def test_next_command_waits_for_late_receipt_instead_of_failing(tmp_path):
    """批量模拟让游戏忙到回执超时时，下一条命令应先等到旧回执，再正常发出。"""
    async def run():
        cache, _, _ = cache_fixture(tmp_path)
        cache.prepare(); live(cache)
        transport = DouyinTransport(cache)
        await transport.connect()
        with pytest.raises(asyncio.TimeoutError):
            await transport._rpc('status', timeout_ms=50)
        old = sent_command(cache)

        async def game():
            await asyncio.sleep(.1)
            atomic_json(cache.mailbox('response'), {**{k: old[k] for k in ('token','runtime','id')}, 'ok': True, 'value': 'old'})
            for _ in range(100):
                await asyncio.sleep(.02)
                command = sent_command(cache)
                if command['id'] != old['id']:
                    atomic_json(cache.mailbox('response'), {**{k: command[k] for k in ('token','runtime','id')}, 'ok': True, 'value': 'new'})
                    return command
        sender = asyncio.create_task(game())
        assert await transport._rpc('status', timeout_ms=2000) == 'new'
        assert (await sender)['id'] != old['id']
        assert transport._pending_file is None
    asyncio.run(run())


@pytest.mark.skipif(os.name != 'nt', reason='Windows 文件锁')
def test_locked_command_file_logs_the_holding_process(tmp_path, monkeypatch, caplog):
    from package.plugin_manager import douyin as module
    monkeypatch.setattr(module, 'REPLACE_DELAYS', (.01, .01))
    target = tmp_path / 'command.json'
    target.write_text('{}', encoding='utf-8')
    holder = open(target, encoding='utf-8')  # CPython 打开时不允许删除/替换，等同游戏正在读
    try:
        with caplog.at_level('ERROR', logger='plugin_manager.douyin'):
            with pytest.raises(PermissionError):
                module.atomic_json(target, {'id': 'x'})
    finally:
        holder.close()
    text = caplog.text
    assert '写入抖音命令文件失败' in text
    assert f'({os.getpid()})' in text, text


def test_command_probe_tells_whether_game_picked_up_the_command(tmp_path):
    cache, _, _ = cache_fixture(tmp_path)
    cache.prepare()
    live(cache, lastSequence=7, busy=True, stall={'count': 2, 'last': 1500, 'max': 9000, 'maxAt': 1})
    probe = cache.command_probe(8)
    assert probe['picked_up'] is False and probe['busy'] is True
    assert probe['stall_max_ms'] == 9000 and probe['stall_count'] == 2
    assert cache.command_probe(7)['picked_up'] is True
    assert cache.token not in json.dumps(probe)
