"""No game, network or audible output: queue/revalidation, cache and real Qt page."""
import asyncio
import copy
import os
import threading
import wave
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from package.plugin_manager.store import PluginConfigStore, default_config, validate_config
from package.plugin_manager import voice_service as voice_service_module


@pytest.fixture(autouse=True)
def voice_logic_enabled(request, monkeypatch):
    """语音辅助已永久停用；其余用例仍验证保留的语音逻辑，所以临时打开。"""
    if request.node.name!='test_voice_assist_is_permanently_disabled':
        monkeypatch.setattr(voice_service_module, 'VOICE_DISABLED', False)


def test_voice_assist_is_permanently_disabled(tmp_path):
    assert voice_service_module.VOICE_DISABLED is True
    store=PluginConfigStore(tmp_path/'plugins.json')
    config=store.snapshot()
    config['bloodmoon']['enabled']=True
    config['bloodmoon']['voice_assist']['enabled']=True
    store.save(config) if hasattr(store,'save') else None
    feature=voice_service_module.VoiceFeature.__new__(voice_service_module.VoiceFeature)
    feature.store=store
    feature.state=SimpleNamespace(installed='s',closing=False)
    assert feature.enabled() is False
from package.plugin_manager.voice_config import (default_voice, integer_chinese, speak_number,
    power_spoken, alert_fragments, generation_fragments, validate_voice)
from package.plugin_manager.voice_audio import ClipCache, resolve_output
from package.plugin_manager.voice_panel import VoicePanel
from package.plugin_manager.voice_service import VoiceFeature


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize('number,expected', [(0,'零'), (10,'十'), (11,'十一'), (20,'二十'),
    (101,'一百零一'), (1001,'一千零一'), (1010,'一千零一十'), (10001,'一万零一'),
    (12345,'一万二千三百四十五'), (100000010,'一亿零一十'), (100010000,'一亿零一万')])
def test_numbers(number, expected):
    assert integer_chinese(number) == expected


@pytest.mark.parametrize('power,spoken', [
    (12345000, '一千两百万'), (12499999, '一千两百万'),
    (12500000, '一千三百万'), (12500001, '一千三百万'),
    (2000000, '两百万'), (20000000, '两千万'), (200000000, '两亿'),
    (999499999, '九亿九千九百万'), (999500000, '十亿'),
    (499999, '零'), (500000, '一百万'), (0, '零'),
])
def test_power_rounds_half_up_to_million_without_decimal(power, spoken):
    assert power_spoken(power) == spoken
    assert set(spoken) <= {f[1] for f in generation_fragments(default_voice(), [], []) if f[0] == 'number'}


def test_legacy_wan_templates_migrate_without_duplicated_units():
    config = validate_voice(dict(single_template='注意：玩家{player}请撤离，有{power}万战力向你潜行',
                                multiple_template='玩家{player}请撤离，有{power}万战力向{place}{number}潜行'))
    assert config['single_template'].startswith('注意：')
    assert '{power}万' not in config['single_template']
    event = dict(player_id=1,player_name='甲',power=12345000,place_name='金鼎',place_number=2,friendly_count=1)
    fragments, text = alert_fragments(event, config)
    assert text == '注意：玩家甲请撤离，有一千两百万战力向你潜行'
    assert ''.join(f[1] for f in fragments) == text


def row(key='march-a', enemy=9, members=None):
    return dict(key=key, enemy_id=enemy, power=987654321, place_name='镇魂鼎', place_number=12,
                arrive_at=100000, members=members or [dict(id=1,name='小甲',power=500),dict(id=2,name='小乙',power=1000)])


def test_template_compilation_base_power_and_short_message():
    config = default_voice()
    event = dict(player_id=2, player_name='小乙', power=987654321, place_name='镇魂鼎', place_number=12, friendly_count=2)
    fragments, message = alert_fragments(event, config)
    assert message == '玩家小乙请撤离，有九亿八千八百万战力向镇魂鼎12潜行'
    assert ('player:2','小乙','小乙') in fragments
    assert ''.join(ch for kind, ch, _ in fragments if kind == 'number') == '九亿八千八百万十二'
    event['friendly_count'] = 1
    _, message = alert_fragments(event, config)
    assert message.endswith('万战力向你潜行') and '镇魂' not in message
    assert power_spoken(100000000) == '一亿'
    assert speak_number('12.30') == list('十二点三')


@pytest.mark.parametrize('template', ['{player.__class__}{power}', '{player!r}{power}', '{player:>10}{power}', '{player'])
def test_template_rejects_unsupported_fields(template):
    with pytest.raises(ValueError):
        validate_voice(dict(single_template=template))


def test_old_configuration_migrates_without_enabling_alerts():
    config = default_config(); config.pop('voice'); config['bloodmoon'].pop('voice_assist')
    result = validate_config(config)
    assert result['voice']['output_device'] == 'CABLE Input'
    assert result['bloodmoon']['voice_assist'] == {'enabled':False}


def test_cache_identity_binds_name_id_and_audio_settings(tmp_path):
    cache = ClipCache(tmp_path); config = default_voice()
    fragments = generation_fragments(config, [dict(id='1',name='同名'),dict(id='2',name='同名')], ['金鼎'])
    a = next(f for f in fragments if f[0] == 'player:1')
    b = next(f for f in fragments if f[0] == 'player:2')
    assert cache.path(a, config) != cache.path(b, config)
    assert cache.path(a, config) != cache.path(a, dict(config,pitch=55))
    assert cache.path(a, config) != cache.path(('player:1','改名','改名'), config)
    assert cache.path(a, config) == cache.path(a, dict(config,output_device='other'))
    path = cache.path(a, config)
    with wave.open(str(path),'wb') as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(24000); out.writeframes(b'\x01\x00' * 1000)
    assert cache.exists(a, config)
    assert cache.assemble([a], config)
    path.write_bytes(b'broken')
    assert not cache.exists(a, config)
    with pytest.raises(RuntimeError, match='预生成'):
        cache.assemble([a],config)


def test_default_output_never_falls_back_to_physical_speaker():
    devices = [dict(index=1,name='Speakers',api='MME',label='Speakers [MME]'),
               dict(index=2,name='CABLE Input (VB)',api='Windows DirectSound',label='CABLE Input (VB) [Windows DirectSound]'),
               dict(index=3,name='CABLE Input (VB)',api='Windows WASAPI',label='CABLE Input (VB) [Windows WASAPI]')]
    with patch('package.plugin_manager.voice_audio.output_devices', return_value=devices):
        assert resolve_output('CABLE Input') == 3
        assert resolve_output(devices[1]['label']) == 2
    with patch('package.plugin_manager.voice_audio.output_devices', return_value=devices[:1]):
        with pytest.raises(RuntimeError,match='不会自动'):
            resolve_output('CABLE Input')


def test_real_panel_templates_test_values_and_id_binding(app, tmp_path):
    store = PluginConfigStore(tmp_path/'plugins.json')
    store.set_voice(dict(engine='edge_cache'))
    panel = VoicePanel(store)
    assert panel.single.text() == default_voice()['single_template']
    assert panel.preview.text() == '玩家测试玩家请撤离，有一亿两千三百万战力向你潜行'
    panel.set_roster([dict(id='123',name='小丙')])
    assert panel.test_event()['player_id'] == '123'
    panel.multi.setChecked(True)
    assert '金鼎6' in panel.preview.text()
    panel.voice.setCurrentText('小风车 · 参考风格女声')
    assert panel.save()
    saved = store.snapshot()
    assert saved['voice']['pitch'] == 55 and saved['voice']['rate'] == -6
    assert 'members' not in saved['voice']
    panel.close()


class Signal:
    def connect(self, callback): pass


class Panel:
    requested = Signal()
    def __init__(self): self.messages=[]
    def set_status(self, value): self.messages.append(value)
    def set_busy(self, value): pass
    def set_roster(self, value): self.roster=value


def feature(tmp_path):
    store = PluginConfigStore(tmp_path/'plugins.json')
    store.set_voice(dict(engine='edge_cache'))
    store.set_bloodmoon({'enabled':True,'voice_assist':{'enabled':True}})
    state = SimpleNamespace(installed='session', closing=False)
    transport = SimpleNamespace(rows=[row()], scope='war:me:side')
    async def call(name):
        return dict(ok=True,map_ui=getattr(transport,'map_open',True),scope=transport.scope,events=copy.deepcopy(transport.rows),
                    march_keys=list(transport.march_keys) if hasattr(transport,'march_keys') else [r['key'] for r in transport.rows])
    transport.season_call = call
    service = VoiceFeature(transport,state,Panel(),store,SimpleNamespace(_power_cache={9:9999999999}))
    service.cache.assemble = lambda fragments, cfg: ''.join(f[1] for f in fragments).encode('utf-8')
    return service, transport


async def until(predicate, timeout=2):
    async def wait():
        while not predicate(): await asyncio.sleep(.01)
    await asyncio.wait_for(wait(), timeout)


def test_fifo_single_playback_and_no_duplicate_march(app, tmp_path):
    async def scenario():
        service, transport = feature(tmp_path)
        transport.rows.append(row('march-b',10))
        spoken=[]; active=0
        async def playback(pcm, config, stop):
            nonlocal active
            active+=1; assert active==1
            spoken.append(pcm.decode('utf-8')); await asyncio.sleep(.03); active-=1
        async def speech(text,config,stop,**kwargs):
            assert await kwargs['before_play']()
            await playback(text.encode(),config,stop);return True
        with patch('package.plugin_manager.voice_service.play',playback),patch('package.plugin_manager.voice_service.speak',speech):
            service.poll(service.store.snapshot())
            await until(lambda:len(service._spoken)==2)
            await asyncio.sleep(.6)
            assert spoken==['镇魂鼎十二危险，小乙请撤离。']
            await service.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('change', ['arrived','departed','rename_guard','scope'])
def test_queued_alert_revalidated_before_playback(app,tmp_path,change):
    async def scenario():
        service, transport = feature(tmp_path)
        entered=asyncio.Event(); release=asyncio.Event(); spoken=[]
        async def playback(pcm,config,stop):
            spoken.append(pcm.decode('utf-8'))
            if len(spoken)==1: entered.set(); await release.wait()
        with patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot()); await asyncio.wait_for(entered.wait(),2)
            transport.rows.append(row('march-b',10))
            await until(lambda:'march-b' in service._queued)
            if change in ('arrived','departed'):
                transport.rows=transport.rows[:1]
            elif change=='rename_guard':
                transport.rows[1]['members']=[dict(id=3,name='小丁',power=50)]
            else:
                transport.scope='new-war'; transport.rows=[]
            release.set()
            await asyncio.sleep(.2)
            if change=='rename_guard':
                assert len(spoken)==2 and '小丁' in spoken[1] and '向你潜行' in spoken[1]
            else:
                assert len(spoken)==1
            await service.close()
    asyncio.run(scenario())


def test_same_march_does_not_repeat_after_temporary_garrison_gap(app,tmp_path):
    async def scenario():
        service, transport = feature(tmp_path); initial=copy.deepcopy(transport.rows)
        transport.march_keys=['march-a']; spoken=[]
        async def playback(pcm,config,stop): spoken.append(pcm)
        with patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot()); await until(lambda:len(spoken)==1)
            transport.rows=[]; await asyncio.sleep(.6)
            transport.rows=initial; await asyncio.sleep(.6)
            assert len(spoken)==1
            await service.close()
    asyncio.run(scenario())


def test_disable_cancels_playback_and_clears_pending(app,tmp_path):
    async def scenario():
        service, transport=feature(tmp_path)
        entered=asyncio.Event(); token=[]
        async def playback(pcm,config,stop):
            token.append(stop); entered.set(); await asyncio.sleep(10)
        with patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot()); await asyncio.wait_for(entered.wait(),2)
            transport.rows.append(row('march-b',10))
            await until(lambda:'march-b' in service._queued)
            service.store.set_bloodmoon({'voice_assist':{'enabled':False}})
            await service.close()
            assert token[0].is_set() and not service._pending and not service._queued
    asyncio.run(scenario())


def test_missing_cache_never_synthesizes_on_alert_path(app,tmp_path):
    async def scenario():
        service,_=feature(tmp_path)
        def missing(*args):raise RuntimeError('缺少预生成语音')
        service.cache.assemble=missing
        with patch.object(service.cache,'ensure',side_effect=AssertionError('online synthesis forbidden')):
            service.poll(service.store.snapshot())
            await until(lambda:any('缺少预生成' in m for m in service.panel.messages))
            await service.close()
    asyncio.run(scenario())


def test_pregenerate_roster_is_bound_to_ids_and_can_resume(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path)
        async def injected():pass
        service.season._ensure_injected=injected
        async def call(name):
            assert name=='voiceRoster'
            return dict(ok=True,account='me:legion',members=[dict(id='101',name='同名'),dict(id='102',name='同名')],places=['金鼎'])
        transport.season_call=call
        generated=set(); calls=[]
        service.cache.exists=lambda f,cfg:f in generated
        async def ensure(f,cfg):
            if f not in generated: generated.add(f);calls.append(f)
        service.cache.ensure=ensure
        service.request('generate',{});await service._manual_task
        first=len(calls)
        assert first>20 and {f[0] for f in generated if f[0].startswith('player:')}=={'player:101','player:102'}
        assert (service.cache.root/'roster.json').is_file()
        with patch.object(service.cache,'ensure',side_effect=AssertionError('cached clips must be skipped before generation')):
            service.request('generate',{});await service._manual_task
        assert len(calls)==first
        assert '复用' in service.panel.messages[-1] and '新增 0 段' in service.panel.messages[-1]
        import json
        manifest=json.loads((service.cache.root/'roster.json').read_text(encoding='utf-8'))
        assert manifest['profile']=={k:service.store.snapshot()['voice'][k] for k in ('voice','pitch','rate')}
        await service.close()
    asyncio.run(scenario())


def test_audio_cancellation_waits_for_output_thread_to_finish():
    from package.plugin_manager.voice_audio import play
    async def scenario():
        started=threading.Event();finished=threading.Event();stop=threading.Event()
        def output(pcm,selection,token):
            started.set(); token.wait(2); finished.set()
        with patch('package.plugin_manager.voice_audio.play_pcm',output):
            job=asyncio.create_task(play(b'pcm',default_voice(),stop))
            await until(started.is_set)
            job.cancel()
            with pytest.raises(asyncio.CancelledError):await job
            assert stop.is_set() and finished.is_set()
    asyncio.run(scenario())


def test_test_playback_keeps_already_spoken_march_ids(app,tmp_path):
    async def scenario():
        service,_=feature(tmp_path);played=[]
        async def playback(pcm,config,stop):played.append(pcm)
        async def ensure(*args):pass
        service.cache.ensure=ensure
        with patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot());await until(lambda:bool(service._spoken))
            event=dict(player_id=1,player_name='测试',power=10000,place_name='金鼎',place_number=1,friendly_count=1)
            service.request('test',event);await service._manual_task
            service.poll(service.store.snapshot());await asyncio.sleep(.2)
            assert len(played)==2  # one actual alert plus the explicit test, no replay of the march
            await service.close()
    asyncio.run(scenario())


def test_qwen_alert_uses_whole_sentence_without_fragment_cache(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path)
        service.store.set_voice(dict(engine='qwen'))
        spoken=[]
        async def speech(text,config,stop,*,before_play=None,status=None):
            assert await before_play()
            spoken.append(text)
            return True
        with patch('package.plugin_manager.voice_service.speak',speech), patch.object(service.cache,'assemble',side_effect=AssertionError('no fragment assembly')):
            service.poll(service.store.snapshot())
            await until(lambda:bool(service._spoken))
            assert len(spoken)==1 and spoken[0].startswith('玩家小乙请撤离')
            await service.close()
    asyncio.run(scenario())


def test_sampling_panel_persists_values_and_disables_irrelevant_controls(app,tmp_path):
    store=PluginConfigStore(tmp_path/'plugins.json');panel=VoicePanel(store)
    assert panel.qwen_temperature.value()==.9 and panel.qwen_top_p.value()==1
    panel.qwen_temperature.setValue(.6);panel.qwen_top_p.setValue(.85)
    panel.qwen_mode.setCurrentIndex(panel.qwen_mode.findData(False))
    assert not panel.qwen_temperature.isEnabled() and not panel.qwen_top_p.isEnabled()
    assert panel.qwen_temperature.isHidden() and panel.qwen_top_p.isHidden()
    assert panel.save()
    loaded=PluginConfigStore(tmp_path/'plugins.json').snapshot()['voice']
    assert (loaded['qwen_temperature'],loaded['qwen_top_p'],loaded['qwen_do_sample'])==(.6,.85,False)
    panel.qwen_mode.setCurrentIndex(panel.qwen_mode.findData(True))
    assert panel.qwen_temperature.isEnabled()
    panel.engine.setCurrentIndex(panel.engine.findData('windows'))
    assert not panel.qwen_mode.isEnabled() and not panel.qwen_temperature.isEnabled()
    assert panel.qwen_mode.isHidden()
    panel.close()


def test_engine_dropdown_shows_only_relevant_configuration(app,tmp_path):
    store=PluginConfigStore(tmp_path/'plugins.json');panel=VoicePanel(store)
    for engine in ('qwen','windows','edge_stream','edge_cache'):
        panel.engine.setCurrentIndex(panel.engine.findData(engine))
        assert panel.server_url.isHidden() == (engine!='qwen')
        assert panel.qwen_mode.isHidden() == (engine!='qwen')
        assert panel.voice.isHidden() == (engine not in ('edge_stream','edge_cache'))
        assert panel.generate_button.isHidden() == (engine!='edge_cache')
        assert panel.windows_voice.isHidden() == (engine=='edge_cache')
        panel.set_busy(True)
        assert not panel.engine.isEnabled() and not panel.windows_voice.isEnabled()
        panel.set_busy(False)
    panel.engine.setCurrentIndex(panel.engine.findData('qwen'))
    panel.fallback.setChecked(False)
    assert panel.windows_voice.isHidden() and not panel.windows_voice.isEnabled()
    panel.fallback.setChecked(True)
    assert not panel.windows_voice.isHidden() and panel.windows_voice.isEnabled()
    panel.close()


def test_device_scan_keeps_gui_responsive_and_preserves_latest_selection(app,tmp_path):
    import time
    from PySide6.QtCore import QTimer,QThreadPool
    QThreadPool.globalInstance().waitForDone(2000);app.processEvents()
    entered=threading.Event();release=threading.Event();worker_ids=[];beats=[]
    def devices():
        worker_ids.append(threading.get_ident());entered.set()
        assert release.wait(2)
        return [dict(label='Headphones [MME]')]
    with patch('package.plugin_manager.voice_panel.output_devices',devices):
        panel=VoicePanel(PluginConfigStore(tmp_path/'plugins.json'))
        try:
            assert panel._device_scan is not None
            panel.refresh();panel.refresh()  # Never start duplicate scans.
            panel.device.addItem('Headphones [MME]','Headphones [MME]')
            panel.device.setCurrentIndex(panel.device.findData('Headphones [MME]'))
            QTimer.singleShot(0,lambda:beats.append(True))
            deadline=time.monotonic()+1
            while not (entered.is_set() and beats) and time.monotonic()<deadline:
                app.processEvents();time.sleep(.005)
            assert beats and not release.is_set()
            assert len(worker_ids)==1 and worker_ids[0]!=threading.get_ident()
            release.set()
            deadline=time.monotonic()+2
            while panel._device_scan is not None and time.monotonic()<deadline:
                app.processEvents();time.sleep(.005)
            assert panel._device_scan is None
            assert panel.device.currentData()=='Headphones [MME]'
        finally:
            release.set();QThreadPool.globalInstance().waitForDone(2000);panel.close()


def test_unrelated_config_update_preserves_voice_draft_without_relayout(app,tmp_path):
    store=PluginConfigStore(tmp_path/'plugins.json');panel=VoicePanel(store)
    panel.qwen_instruction.setText('尚未保存的语气描述')
    panel.qwen_mode.setCurrentIndex(panel.qwen_mode.findData(False))
    with patch.object(panel,'_sync_values',side_effect=AssertionError('unchanged voice must not rebuild')):
        panel.sync(store.snapshot())
    assert panel.qwen_instruction.text()=='尚未保存的语气描述'
    assert panel.qwen_mode.currentData() is False
    panel.close()


@pytest.mark.parametrize('engine',['qwen','edge_cache'])
def test_roster_test_speaks_each_name_serially_in_selected_template(app,tmp_path,engine):
    async def scenario():
        service,transport=feature(tmp_path);service.store.set_voice(dict(engine=engine))
        roster=[dict(id=101,name='小甲'),dict(id=102,name='小乙'),dict(id=103,name='小丙')]
        async def injected(): pass
        service.season._ensure_injected=injected
        async def call(name):
            assert name=='voiceRoster'
            return dict(ok=True,members=roster)
        transport.season_call=call
        spoken=[];ids=set();active=0
        async def output(text,*args,**kwargs):
            nonlocal active
            active+=1;assert active==1
            assert service._testing
            spoken.append(text.decode() if isinstance(text,bytes) else text)
            await asyncio.sleep(.005);active-=1
            return True
        async def ensure(fragment,config):
            if fragment[0].startswith('player:'):ids.add(fragment[0])
        service.cache.ensure=ensure;service._spoken.add('already-spoken')
        event=dict(player_id='test',player_name='占位玩家',power=12345000,place_name='金鼎',place_number=6,friendly_count=2)
        with patch('package.plugin_manager.voice_service.speak',output),patch('package.plugin_manager.voice_service.play',output):
            service.request('test_roster',event);await service._manual_task
        assert len(spoken)==3 and all(member['name'] in text for member,text in zip(roster,spoken))
        assert all('一千两百万' in text and '金鼎' in text for text in spoken)
        assert '3/3' in ' '.join(service.panel.messages)
        assert '共 3 人' in service.panel.messages[-1]
        assert service._spoken=={'already-spoken'} and not service._testing
        if engine=='edge_cache':assert ids=={'player:101','player:102','player:103'}
        await service.close()
    asyncio.run(scenario())


def test_roster_test_stop_prevents_remaining_names(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path);service.store.set_voice(dict(engine='qwen'))
        async def injected():pass
        service.season._ensure_injected=injected
        async def call(name):return dict(ok=True,members=[dict(id=1,name='甲'),dict(id=2,name='乙')])
        transport.season_call=call;entered=asyncio.Event();spoken=[]
        async def speech(text,*args,**kwargs):
            spoken.append(text);entered.set();await asyncio.sleep(10)
        event=dict(player_id='test',player_name='测试',power=12345000,place_name='金鼎',place_number=6,friendly_count=1)
        with patch('package.plugin_manager.voice_service.speak',speech):
            service.request('test_roster',event);await asyncio.wait_for(entered.wait(),2)
            service.request('stop',{})
            with pytest.raises(asyncio.CancelledError):await service._manual_task
        assert len(spoken)==1 and '甲' in spoken[0] and '向你潜行' in spoken[0]
        assert service._manual_stop.is_set() and not service._testing
        await service.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('condition',['disconnected','empty','changed'])
def test_roster_test_rejects_unavailable_roster_or_changed_session(app,tmp_path,condition):
    async def scenario():
        service,transport=feature(tmp_path)
        if condition=='disconnected':service.state.installed=None
        async def injected():pass
        service.season._ensure_injected=injected
        async def call(name):
            if condition=='changed':service.state.installed='another-session'
            return dict(ok=True,members=[])
        transport.season_call=call
        with patch('package.plugin_manager.voice_service.speak',side_effect=AssertionError('no playback')):
            service.request('test_roster',{});await service._manual_task
        assert service.panel.messages[-1].startswith('语音操作失败：')
        assert not service._testing
        await service.close()
    asyncio.run(scenario())


def test_roster_button_submits_current_test_parameters(app,tmp_path):
    panel=VoicePanel(PluginConfigStore(tmp_path/'plugins.json'));requests=[]
    panel.requested.connect(lambda op,args:requests.append((op,args)))
    panel.multi.setChecked(True);panel.test_power.setText('1234.5');panel.number.setValue(9)
    panel.roster_test_button.click()
    assert requests[0][0]=='test_roster'
    assert requests[0][1]['friendly_count']==2 and requests[0][1]['place_number']==9
    assert requests[0][1]['power']=='12345000.0'
    panel.set_busy(True);assert not panel.roster_test_button.isEnabled()
    panel.close()


def test_master_on_with_voice_off_never_starts_monitor_or_synthesizes(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path)
        service.store.set_bloodmoon({'voice_assist':{'enabled':False}})
        for on in (False,True,False,True):
            service.store.set_bloodmoon({'enabled':on})
            with patch.object(transport,'season_call',side_effect=AssertionError('voice disabled; no reads')),patch('package.plugin_manager.voice_service.speak',side_effect=AssertionError('voice disabled; no TTS')):
                service.poll(service.store.snapshot());await asyncio.sleep(0)
                assert service._monitor_task is None and service._speaker_task is None
                assert service.store.snapshot()['bloodmoon']['voice_assist']['enabled'] is False
        await service.close()
    asyncio.run(scenario())


def test_leaving_map_stops_playback_even_when_cached_marches_remain(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path);entered=asyncio.Event();tokens=[]
        async def playback(pcm,config,stop):
            tokens.append(stop);entered.set()
            while not stop.is_set():await asyncio.sleep(.01)
        with patch('package.plugin_manager.voice_service.play',playback):
            transport.map_open=False
            service.poll(service.store.snapshot());await asyncio.sleep(.08)
            assert not tokens
            transport.map_open=True
            await asyncio.wait_for(entered.wait(),2)
            transport.map_open=False
            await until(lambda:tokens[0].is_set())
            await asyncio.sleep(.1)
            assert len(tokens)==1 and not service._pending
            await service.close()
    asyncio.run(scenario())


def test_voice_logs_explain_gate_scan_queue_and_completion(app,tmp_path,caplog):
    import logging
    async def scenario():
        service,transport=feature(tmp_path)
        async def playback(*args):pass
        with caplog.at_level(logging.INFO,logger='plugin_manager'),patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot());await until(lambda:bool(service._spoken))
            for marker in ('血月语音[开关]','血月语音[启动]','血月语音[入队]','血月语音[完成]'):
                assert marker in caplog.text
            assert '血月语音[扫描]' not in caplog.text
            assert '血月语音[战力比较]' not in caplog.text
            assert '小乙' in caplog.text and 'CABLE Input' in caplog.text
            await service.close()
    asyncio.run(scenario())


def test_voice_unchanged_gate_stays_quiet_across_heartbeat_intervals(app,tmp_path,caplog):
    import logging
    service,_=feature(tmp_path)
    with caplog.at_level(logging.INFO,logger='plugin_manager'):
        with patch('package.plugin_manager.voice_service.time.monotonic',side_effect=[0,31,3600,3601]):
            for _ in range(3): service._report('开关',{'enabled':True})
            service._report('开关',{'enabled':False})
    assert caplog.text.count('血月语音[开关]')==2


def test_voice_diagnostics_available_in_debug_and_failures_remain_visible(app,tmp_path,caplog):
    import logging
    service,_=feature(tmp_path)
    with caplog.at_level(logging.DEBUG,logger='plugin_manager'):
        with patch('package.plugin_manager.voice_service.time.monotonic',side_effect=[0,1,31,32]):
            service._report('扫描',{'eligible':0},minimum=5,level=logging.DEBUG)
            service._report('扫描',{'eligible':1},minimum=5,level=logging.DEBUG)
            service._report('扫描',{'eligible':1},minimum=5,level=logging.DEBUG)
            service._report('扫描失败',{'error':'断线'},every=30,minimum=5,level=logging.WARNING)
    assert caplog.text.count('血月语音[扫描]')==2
    assert any(r.levelno==logging.WARNING and '扫描失败' in r.message for r in caplog.records)


@pytest.mark.parametrize('enemy,guard,expected',[(999,1000,False),(1000,1000,False),(1001,1000,True),
    (10000001,10000000,True),(10000000,10000001,False)])
def test_only_strictly_stronger_enemy_enters_voice_queue(app,tmp_path,enemy,guard,expected):
    async def scenario():
        service,transport=feature(tmp_path);spoken=[]
        transport.rows=[dict(row(members=[dict(id=1,name='较弱驻守者',power=1),dict(id=2,name='最高驻守者',power=guard)]),power=enemy)]
        async def playback(pcm,config,stop):spoken.append(pcm)
        with patch('package.plugin_manager.voice_service.play',playback):
            service.poll(service.store.snapshot())
            if expected:await until(lambda:bool(spoken))
            else:await asyncio.sleep(.1)
            assert bool(spoken)==expected
            if expected:assert '最高驻守者' in spoken[0].decode()
            else:assert not service._queued and not service._pending
            await service.close()
    asyncio.run(scenario())


def test_unknown_garrison_power_waits_instead_of_authorizing_speech(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path)
        transport.rows=[row(members=[dict(id=77,name='未知战力',power=None)])]
        with patch('package.plugin_manager.voice_service.play',side_effect=AssertionError('unknown comparison')):
            service.poll(service.store.snapshot());await asyncio.sleep(.1)
            assert not service._queued and not service._pending
            await service.close()
    asyncio.run(scenario())


def test_higher_garrison_power_during_generation_discards_audio_before_play(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path);service.store.set_voice(dict(engine='qwen'))
        checked=asyncio.Event()
        async def speech(text,config,stop,*,before_play=None,status=None):
            transport.rows[0]['members'][1]['power']=transport.rows[0]['power']+1
            assert not await before_play()
            checked.set();return False
        with patch('package.plugin_manager.voice_service.speak',speech):
            service.poll(service.store.snapshot());await asyncio.wait_for(checked.wait(),2)
            await asyncio.sleep(.05)
            assert not service._spoken
            await service.close()
    asyncio.run(scenario())


def test_simultaneous_alerts_group_by_place_and_name_highest_guard_in_order(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path);service.store.set_voice(dict(engine='qwen'));spoken=[]
        a=dict(row('a',9,members=[dict(id=1,name='甲',power=1000)]),place_name='金鼎',place_number=3)
        b=dict(row('b',10,members=[dict(id=2,name='乙',power=1000)]),place_name='铜鼎',place_number=5)
        transport.rows=[a,b,dict(a,key='a-second-enemy',enemy_id=11)]
        async def speech(text,config,stop,*,before_play=None,status=None):
            assert await before_play();spoken.append(text);return True
        with patch('package.plugin_manager.voice_service.speak',speech):
            service.poll(service.store.snapshot());await until(lambda:len(service._spoken)==3)
            assert spoken==['金鼎三、铜鼎五危险，甲、乙请撤离。']
            await service.close()
    asyncio.run(scenario())


def test_batch_rebuilds_when_one_danger_expires_during_generation(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path);service.store.set_voice(dict(engine='qwen'));spoken=[];attempted=[]
        transport.rows=[dict(row('a'),place_name='金鼎',place_number=3),dict(row('b',10),place_name='铜鼎',place_number=5)]
        async def speech(text,config,stop,*,before_play=None,status=None):
            attempted.append(text)
            if len(attempted)==1:transport.rows=transport.rows[:1]
            if not await before_play():return False
            spoken.append(text);return True
        with patch('package.plugin_manager.voice_service.speak',speech):
            service.poll(service.store.snapshot());await until(lambda:bool(service._spoken))
            assert len(attempted)==2 and '危险' in attempted[0]
            assert len(spoken)==1 and '铜鼎' not in spoken[0]
            await service.close()
    asyncio.run(scenario())


def test_garrison_changes_during_stream_generation_prevent_stale_speech(app,tmp_path):
    async def scenario():
        service,transport=feature(tmp_path)
        service.store.set_voice(dict(engine='qwen'))
        checked=asyncio.Event()
        async def speech(text,config,stop,*,before_play=None,status=None):
            transport.rows=[]
            assert not await before_play()
            checked.set()
            return False
        with patch('package.plugin_manager.voice_service.speak',speech):
            service.poll(service.store.snapshot())
            await asyncio.wait_for(checked.wait(),2)
            await asyncio.sleep(.05)
            assert not service._spoken
            await service.close()
    asyncio.run(scenario())
