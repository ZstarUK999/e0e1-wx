"""血月战场功能的测试：假 transport + 真面板，不连接微信与 CDP。"""
import asyncio
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from package.plugin_manager.features import SeasonFeature
from package.plugin_manager.panels import BloodmoonPanel
from package.plugin_manager.state import RuntimeState
from package.plugin_manager.store import PluginConfigStore


def test_flag_probe_passive_panel_is_available(tmp_path):
    app=QApplication.instance() or QApplication([])
    store=PluginConfigStore(tmp_path/'plugins.json')
    panel=BloodmoonPanel(store)
    assert panel.probe_box.isHidden()
    panel.tools_toggle.setChecked(True)
    assert not panel.probe_box.isHidden() and panel.voice_box.isHidden()
    calls=[]
    class Transport:
        async def season_call(self,name,payload=None):calls.append(name);return {'ok':True}
        async def season_inject(self):calls.append('inject')
    state=RuntimeState();state.installed='s'
    feature=SeasonFeature(Transport(),state,panel,store)
    feature.set_probing(True)
    assert feature._probing and not calls
    feature.set_probing(False)
    assert not feature._probing
    panel.close()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class FakeTransport:
    def __init__(self, flags=None, march=None, candidates=None, receipts=None):
        self.calls = []
        self.flags = flags or {"ok": True, "source": "season_map", "server_now": 1, "groups": []}
        self.march = march or {"ok": True, "move": None, "speed_up": {"available": False, "reasons": ["自己不在行军中"], "times": 0}}
        self.candidates = candidates or {"ok": True, "node": {"x": 1, "y": 2}, "self_state": 1,
                                         "self_plan_power": 1000, "attack": [], "defense": []}
        self.receipts = receipts or {}

    async def season_inject(self):
        self.calls.append("season_inject")
        return True

    async def season_call(self, name, payload=None):
        self.calls.append((name, payload))
        if name in ('automationConfigure','automationEvents') and name not in self.receipts:
            return {'ok':True,'scan_ready':True,'battle_live':True,'events':[],'cursor':0,'attack_status':'JS自主运行',
                    'speed_status':'JS自主运行','attack_latency':{'sample_count':0}}
        if name == "flags":
            return self.flags
        if name == "march":
            return self.march
        if name == "candidates":
            return self.candidates
        if name in self.receipts:
            result = self.receipts[name]
            if name == 'attack' and isinstance(result, dict) and result.get('ok') is True:
                return dict(result, dispatched=True, request_sent=True)
            return result
        return {"ok": True, "dispatched": True, "request_sent": True}


def build(transport, tmp_path):
    store = PluginConfigStore(tmp_path / "plugin.json")
    panel = BloodmoonPanel(store)
    state = RuntimeState()
    state.installed = "resident"
    return SeasonFeature(transport, state, panel, store)


def config(**overrides):
    bloodmoon = {"enabled": True,
                 "flag_probe": {"refresh_seconds": 5, "top_members": 3},
                 "speed_up": {"enabled": False, "max_times": 3, "safety_margin_seconds": 2, "poll_seconds": 2},
                 "attack": {"enabled": False, "power_ratio": 100, "power_limit": 0, "max_battles": 10, "wait_seconds": 3},
                 "stealth_mark": {"enabled": False}}
    bloodmoon.update(overrides)
    return {"bloodmoon": bloodmoon}


def test_flags_grouped_by_legion_and_sorted_by_power(app, tmp_path):
    transport = FakeTransport(flags={"ok": True, "source": "season_map", "groups": [
        {"legionId": 2, "title": "阴司乙", "power": 300, "members": [
            {"roleId": 3, "name": "丙", "power": 50, "flag": "风旗", "flagLv": 2, "stateName": "待命", "stealth": False, "note": "克水旗"},
            {"roleId": 1, "name": "甲", "power": 200, "flag": "水旗", "flagLv": 0, "stateName": "行军", "stealth": True, "note": ""},
        ]},
        {"legionId": 1, "title": "阴司甲", "power": 900, "members": [
            {"roleId": 2, "name": "乙", "power": 800, "flag": "火旗", "flagLv": 1, "stateName": "待命", "stealth": False, "note": ""},
        ]},
    ]})
    feature = build(transport, tmp_path)

    asyncio.run(feature.probe_once())

    rows = feature.panel.probe_tree
    assert rows.topLevelItemCount() == 2
    first = rows.topLevelItem(0)
    assert first.text(0) == "阴司甲（1人）"
    # 组内按战力降序
    second = rows.topLevelItem(1)
    assert [second.child(i).text(0) for i in range(second.childCount())] == ["甲", "丙"]
    assert second.child(0).text(2) == "水旗"
    assert "隐身中" in second.child(0).text(3)
    assert "战旗" in feature.panel.probe_subject.text()


def test_preview_source_says_flags_not_sent(app, tmp_path):
    transport = FakeTransport(flags={"ok": True, "source": "preview_signup", "groups": [
        {"legionId": 7, "title": "本阴司报名（bTime 7）", "power": 0,
         "members": [{"roleId": 11, "name": "#11", "power": 0, "flag": "未下发", "note": "战旗未下发"}]},
    ]})
    feature = build(transport, tmp_path)

    asyncio.run(feature.probe_once())

    assert "战旗未下发" in feature.panel.probe_subject.text()
    assert feature.panel.probe_tree.topLevelItem(0).child(0).text(2) == "未下发"


def test_stealth_marks_follow_master_and_child_switch(app, tmp_path):
    transport = FakeTransport()
    feature = build(transport, tmp_path)

    asyncio.run(feature.poll(config(stealth_mark={"enabled": True})))
    assert ("marks", {"on": True}) in transport.calls

    asyncio.run(feature.poll(config(stealth_mark={"enabled": False})))
    assert ("marks", {"on": False}) in transport.calls
    assert sum(isinstance(c, tuple) and c[0] == "marks" for c in transport.calls) == 2
    assert ("march", {"interval_seconds": 0}) not in transport.calls
    assert ("candidates", {"compact": True}) not in transport.calls
    asyncio.run(feature.poll(config(enabled=False)))
    assert ("stop", None) in transport.calls


def test_hp_forecast_follows_switches_even_outside_the_battlefield(app, tmp_path):
    transport = FakeTransport()
    feature = build(transport, tmp_path)
    sent = lambda: [c[1] for c in transport.calls if isinstance(c, tuple) and c[0] == "hpForecast"]

    asyncio.run(feature.poll(config()))
    assert sent() == []  # 默认关闭，不碰游戏
    asyncio.run(feature.poll(config(hp_forecast={"enabled": True})))
    feature._battle_live = False
    asyncio.run(feature.poll(config(hp_forecast={"enabled": True})))
    assert sent() == [{"on": True}]
    asyncio.run(feature.poll(config(hp_forecast={"enabled": False})))
    assert sent() == [{"on": True}, {"on": False}]


def test_hp_events_are_listed_in_the_panel(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    rows = [("hp_battle", {"n": 2, "other": 9, "result": "胜", "pet_name": "玄冥", "start_text": "≤70%",
                           "next_text": "48.2%", "energy_after": 90}),
            ("hp_replay", {"matched": 2, "pet_name": "更鬼", "start_percent": 66.1, "energy": 91,
                           "predicted_text": "≤70%", "verdict": "换鬼仆后未复活不生效"}),
            ("hp_pet_swap", {"ok": True, "message": "已换成玄冥"}), ("debug_trace", {"step": "x"})]
    feature._display_automation({"stream_id": "s", "events": [
        {"seq": i + 1, "kind": kind, "detail": detail} for i, (kind, detail) in enumerate(rows)], "cursor": 4})
    text = feature.panel.hp_records.toPlainText()
    assert len(text.splitlines()) == 3
    assert "第 2 局 对玩家 9 胜：阵眼 玄冥，开局预估 ≤70%，下场 48.2%（耐力 90）" in text
    assert "实际鬼仆 更鬼" in text and "结论：换鬼仆后未复活不生效" in text
    assert "换鬼仆按钮：已换成玄冥" in text


def test_config_partial_patch_keeps_sibling_values(app, tmp_path):
    store = PluginConfigStore(tmp_path / "plugin.json")
    store.set_bloodmoon({"speed_up": {"enabled": True}})
    store.set_bloodmoon({"speed_up": {"max_times": 7}})
    speed = store.snapshot()["bloodmoon"]["speed_up"]
    assert speed == {"enabled": True, "max_times": 0, "safety_margin_seconds": 0, "poll_seconds": 2, "interval_seconds": 0}


def test_config_rejects_bad_values(app, tmp_path):
    store = PluginConfigStore(tmp_path / "plugin.json")
    for bad in ({"attack": {"power_ratio": 0}}, {"attack": {"max_battles": -1}},
                {"flag_probe": {"refresh_seconds": 0}}, {"stealth_mark": {"enabled": 1}},
                {"hp_forecast": {"enabled": 1}}, {"hp_forecast": {"enabled": True, "x": 1}}):
        with pytest.raises(ValueError):
            store.set_bloodmoon(bad)


def test_disabled_master_switch_does_not_inject(app, tmp_path):
    transport = FakeTransport()
    feature = build(transport, tmp_path)

    asyncio.run(feature.poll(config(enabled=False)))

    assert transport.calls == []


def test_reset_waits_for_action_lock(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    async def scenario():
        async with feature._lock:
            task = asyncio.create_task(feature.handle('reset', {}))
            await asyncio.sleep(0)
            assert not feature.transport.calls
            assert not task.done()
        await task
    asyncio.run(scenario())
    assert ('reset', None) in feature.transport.calls


def test_power_limit_supports_real_game_scale_and_integer_roundtrip(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    value = 12345678901
    feature.store.set_bloodmoon({'attack': {'power_limit': value}})
    feature.panel.sync(feature.store.snapshot())
    assert feature.panel.attack_limit.value() == value / 10000
    assert feature.panel._attack_patch()['attack']['power_limit'] == value
    assert type(feature.panel._attack_patch()['attack']['power_limit']) is int


def test_attack_limit_wan_input_and_legacy_battle_cap_retired(app,tmp_path):
    feature=build(FakeTransport(),tmp_path)
    feature.panel.attack_limit.setValue(1650.5)
    patch=feature.panel._attack_patch()
    assert patch['attack']['power_limit']==16505000
    assert patch['attack']['max_battles']==0
    feature.store.set_bloodmoon(dict(attack=dict(power_limit=16500000,max_battles=3)))
    assert feature.panel.attack_limit.value()==1650
    assert feature.store.snapshot()['bloodmoon']['attack']['max_battles']==0
    assert not hasattr(feature.panel,'attack_max')


def test_bloodmoon_master_preserves_explicitly_disabled_voice(app,tmp_path):
    feature=build(FakeTransport(),tmp_path)
    feature.store.set_bloodmoon({'enabled':True,'voice_assist':{'enabled':True}})
    feature.panel.sub_switches['voice_assist'].setChecked(False)
    for on in (False,True,False,True):
        feature.panel.enabled.setChecked(on)
        assert feature.store.snapshot()['bloodmoon']['voice_assist']['enabled'] is False
        assert not feature.panel.sub_switches['voice_assist'].isChecked()


def test_season_poll_starts_voice_after_injection_and_propagates_disabled_state(app,tmp_path):
    feature=build(FakeTransport(),tmp_path);calls=[]
    class Voice:
        def poll(self,config):
            calls.append((feature._injected,config['bloodmoon']['enabled']))
        def reset(self):calls.append('reset')
    feature.voice=Voice();feature._schedule_power_query=lambda:None
    feature.store.set_bloodmoon({'enabled':True,'voice_assist':{'enabled':True}})
    async def scenario():
        await feature.poll(feature.store.snapshot())
        assert calls[-1]==(True,True)
        feature.store.set_bloodmoon({'enabled':False})
        await feature.poll(feature.store.snapshot())
        assert calls[-1][1] is False
    asyncio.run(scenario())


def test_member_summary_honours_top_members_setting(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    feature.store.set_bloodmoon({'flag_probe': {'top_members': 5}})
    members = [{'name': f'm{i}', 'flag': f'f{i}', 'power': 700-i*100} for i in range(7)]
    feature.panel.set_flags([{'title': 'group', 'members': members}], 'source')
    row = feature.panel.probe_tree.topLevelItem(0)
    assert 'm4·f4' in row.text(2) and 'm5·f5' not in row.text(2)
    assert row.childCount() == 7
    assert not row.isExpanded()
    assert '战力 700' in row.text(2)
    row.setExpanded(True)
    assert row.child(6).text(0) == 'm6'


def test_ready_poll_preserves_probe_running_button_state(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    feature.store.set_bloodmoon({'enabled': True})
    feature.panel.set_ready(True)
    feature.panel.set_probe_running(True)
    feature.panel.set_ready(True)
    assert not feature.panel.probe_start.isEnabled()
    assert feature.panel.probe_stop.isEnabled()


def test_decision_log_contains_branch_inputs_and_marks_error(app, tmp_path, caplog):
    from package.plugin_manager.features import season as season_module
    season_module._DECISION_LOG.clear()
    transport = FakeTransport(receipts={'diagnose': {'ok': True, 'mark_error': {'message': 'node destroyed'}}})
    feature = build(transport, tmp_path)
    with caplog.at_level('DEBUG', logger='plugin_manager'):
        asyncio.run(feature.poll(config(stealth_mark={'enabled': True})))
    assert '"max_times": 3' in caplog.text
    assert '"installed": true' in caplog.text
    assert 'node destroyed' in caplog.text


def test_master_off_blocks_manual_probe_and_stops_running_probe(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    feature.panel.set_ready(True)
    assert not feature.panel.probe_start.isEnabled()
    assert not hasattr(feature.panel, "speed_enabled")
    assert not hasattr(feature.panel, "attack_enabled")
    assert not hasattr(feature.panel, "mark_enabled")
    assert feature.panel.diagnose_button.isEnabled()
    asyncio.run(feature.handle('probe', {'on': True}))
    assert not feature.transport.calls
    feature.set_probing(True)
    asyncio.run(feature.poll({'bloodmoon': {'enabled': False}}))
    assert not feature._probing


def test_master_toggle_preserves_parameters_without_child_switches(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    feature.store.set_bloodmoon({'enabled': True, 'speed_up': {'enabled': True}})
    feature.panel.set_ready(True)
    assert not hasattr(feature.panel, "speed_enabled")
    feature.store.set_bloodmoon({'enabled': False})
    assert not hasattr(feature.panel, "speed_enabled")
    assert feature.store.snapshot()['bloodmoon']['speed_up']['enabled'] is True
    assert '全部血月功能暂停' in feature.panel.master_status.text()


def test_automatic_flag_probe_pauses_until_battlefield_is_ready(app,tmp_path):
    async def run():
        transport=FakeTransport(receipts={'automationConfigure':{'ok':True,'scan_ready':False,'battle_live':False},
                                          'automationEvents':{'ok':True,'scan_ready':True,'battle_live':True}})
        feature=build(transport,tmp_path)
        feature.set_probing(True)
        enabled=config(stealth_mark={'enabled':True})
        await feature.poll(enabled)
        assert ('flags',None) not in transport.calls
        assert ('diagnose',None) not in transport.calls
        feature._next_events=0
        await feature.poll(enabled)
        assert transport.calls.count(('flags',None))==1
        assert transport.calls.count(('diagnose',None))==1
        transport.receipts['automationEvents']['scan_ready']=False
        transport.receipts['automationEvents']['battle_live']=False
        feature._next_events=0
        feature._next_mark_check=0
        await feature.poll(enabled)
        assert transport.calls.count(('flags',None))==1
        assert transport.calls.count(('diagnose',None))==1
        assert feature._snapshot is None
    asyncio.run(run())


def test_preentry_persists_flags_and_power_but_skips_other_features(app,tmp_path):
    from package.plugin_manager.legion_scan_store import LegionScanStore
    async def run():
        transport=FakeTransport(
            flags={'ok':True,'source':'season_map','war_id':'w1','groups':[{'legionId':42,'title':'甲',
                   'members':[{'roleId':12000100,'name':'玩家','flagId':7,'power':123,'profile_power':456}]}]},
            receipts={'automationConfigure':{'ok':True,'scan_ready':True,'battle_live':False},
                      'playerPower':{'ok':True,'roleId':12000100,'power':456}})
        feature=build(transport,tmp_path)
        feature.player_db=LegionScanStore(tmp_path/'scan.db')
        voice_calls=[]
        feature.voice=type('Voice',(),{'poll':lambda self, cfg:voice_calls.append(cfg)})()
        feature.set_probing(True)
        await feature.poll(config(stealth_mark={'enabled':True}))
        assert not any(c[0]=="playerPower" for c in transport.calls)
        assert not voice_calls
        assert not any(isinstance(call,tuple) and call[0] in ('marks','diagnose') for call in transport.calls)
        with feature.player_db.connect() as db:
            row=db.execute('SELECT flag_id,battle_power,profile_power FROM scan_bloodmoon_players').fetchone()
        assert tuple(row)==(7,123,456)
    asyncio.run(run())


def test_new_config_has_no_speedup_cap(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    assert feature.store.snapshot()['bloodmoon']['speed_up']['max_times'] == 0
    assert not hasattr(feature.panel, 'speed_times')
    assert not hasattr(feature.panel,'attack_max')
    assert feature.store.snapshot()['bloodmoon']['attack']['max_battles'] == 0
    assert feature.panel.speed_interval.value() == 0
    feature.panel.speed_interval.setValue(7)
    feature.store.set_bloodmoon(feature.panel._speed_patch())
    assert feature.store.snapshot()['bloodmoon']['speed_up']['interval_seconds'] == 7
    with pytest.raises(ValueError):
        feature.store.set_bloodmoon({'speed_up': {'interval_seconds': -1}})


def test_real_power_display_units_preserve_top_three_order(app, tmp_path):
    powers = [123456789, 90000000, 80000000, 99999]
    transport = FakeTransport(flags={'ok': True, 'source': 'season_map', 'groups': [
        {'title': '阴司甲', 'power': sum(powers), 'members': [
            {'roleId': i, 'name': '玩家'+str(i), 'power': power, 'flag': '水旗'}
            for i, power in enumerate(powers)]}]})
    feature = build(transport, tmp_path)
    asyncio.run(feature.probe_once())
    row = feature.panel.probe_tree.topLevelItem(0)
    assert not row.isExpanded()
    assert '1.23亿' in row.text(2) and '玩家2' in row.text(2)
    assert '玩家3' not in row.text(2)
    assert [row.child(i).text(0) for i in range(4)] == ['玩家0','玩家1','玩家2','玩家3']


def test_member_power_labels_distinguish_missing_base_season_and_total():
    row = SeasonFeature._member_row({'name': '甲', 'power': 10000000,
        'season_power': 2000000, 'total_power': 12000000})
    assert row['power'] == '1000.0万'
    assert '赛季战力：200.0万' in row['note']
    assert '综合战力：1200.0万' in row['note']
    assert SeasonFeature._member_row({'power': None})['power'] == '未下发'


def test_routine_decision_logs_are_debug_throttled_and_info_has_no_heartbeat(monkeypatch, caplog):
    from package.plugin_manager.features import season as module
    module._DECISION_LOG.clear()
    clock = [0.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    with caplog.at_level('INFO', logger='plugin_manager'):
        for index in range(100):
            module._decision('poll', {'tick': index})
        module._decision('target_selected', {'roleId': 1})
        clock[0] = 60
        module._decision('target_selected', {'roleId': 1})
        module._decision('target_selected', {'roleId': 2})
    assert '血月决策 poll ' not in caplog.text
    assert sum('target_selected' in record.message for record in caplog.records) == 2
    caplog.clear()
    module._DECISION_LOG.clear()
    clock[0] = 0
    with caplog.at_level('DEBUG', logger='plugin_manager'):
        module._decision('poll', {'tick': 1})
        clock[0] = 10
        module._decision('poll', {'tick': 2})
        clock[0] = 30
        module._decision('poll', {'tick': 3})
    assert len(caplog.records) == 2
    assert all(record.levelname == 'DEBUG' for record in caplog.records)


def test_attack_order_switch_saves_immediately_and_restores(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel, store = feature.panel, feature.store
    assert not panel.attack_lowest_first.isChecked()
    assert store.snapshot()['bloodmoon']['attack']['lowest_power_first'] is False
    panel.attack_lowest_first.setChecked(True)
    assert store.snapshot()['bloodmoon']['attack']['lowest_power_first'] is True
    restored = PluginConfigStore(store.path)
    assert restored.snapshot()['bloodmoon']['attack']['lowest_power_first'] is True
    assert BloodmoonPanel(restored).attack_lowest_first.isChecked()
    store.set_bloodmoon({'attack': {'lowest_power_first': False}})
    assert not panel.attack_lowest_first.isChecked()
    assert panel._attack_patch()['attack']['lowest_power_first'] is False


@pytest.mark.parametrize('invalid', [0, 1, 'false', None])
def test_attack_order_requires_boolean(app, tmp_path, invalid):
    feature = build(FakeTransport(), tmp_path)
    with pytest.raises(ValueError, match='lowest_power_first'):
        feature.store.set_bloodmoon({'attack': {'lowest_power_first': invalid}})


@pytest.mark.parametrize('invalid', [True, '0.25', -0.1, 3600.001, float('nan'), float('inf')])
def test_speed_interval_rejects_invalid_numeric_values(app, tmp_path, invalid):
    feature = build(FakeTransport(), tmp_path)
    with pytest.raises(ValueError, match='interval_seconds'):
        feature.store.set_bloodmoon({'speed_up': {'interval_seconds': invalid}})


def test_shared_attack_lead_config_saves_and_restores(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    assert feature.panel.attack_lead.value() == 200
    feature.panel.attack_lead.setValue(750)
    feature.store.set_bloodmoon(feature.panel._attack_patch())
    restored = PluginConfigStore(feature.store.path)
    assert restored.snapshot()['bloodmoon']['attack']['lead_ms'] == 750
    assert BloodmoonPanel(restored).attack_lead.value() == 750
    feature.store.set_bloodmoon({'attack': {'lead_ms': 0}})
    assert feature.panel.attack_lead.value() == 0
    for invalid in (-1, 10001, 0.2, True):
        with pytest.raises(ValueError, match='lead_ms'):
            feature.store.set_bloodmoon({'attack': {'lead_ms': invalid}})


def test_dynamic_lead_switch_persists_and_syncs(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    assert feature.store.snapshot()['bloodmoon']['attack']['dynamic_lead'] is False
    feature.panel.attack_dynamic_lead.setChecked(True)
    assert feature.store.snapshot()['bloodmoon']['attack']['dynamic_lead'] is True
    assert feature.panel._attack_patch()['attack']['dynamic_lead'] is True
    restored=type(feature.store)(feature.store.path)
    assert restored.snapshot()['bloodmoon']['attack']['dynamic_lead'] is True
    feature.store.set_bloodmoon({'attack':{'dynamic_lead':False}})
    assert feature.panel.attack_dynamic_lead.isChecked() is False


def test_calibration_defaults_persist_and_reach_the_game(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    attack = feature.store.snapshot()['bloodmoon']['attack']
    assert (attack['mode'], attack['calibrate'], attack['lead_ms'], attack['shot_gap_ms']) == ('predictive', True, 200, 0)
    assert (attack['barrier_arrival_ms'], attack['barrier_battle_ms'], attack['barrier_guard_ms']) == (0, 0, 10)
    panel = feature.panel
    assert panel.timing_toggle.isVisibleTo(panel) and not panel.timing.isVisibleTo(panel)
    panel.timing_toggle.setChecked(True)
    assert panel.timing.isVisibleTo(panel)
    assert panel.attack_calibrate.isChecked() and not panel.attack_dynamic_lead.isEnabled()
    panel.attack_shot_gap.setValue(25)
    panel.attack_barriers['barrier_guard_ms'].setValue(12)
    feature.store.set_bloodmoon(panel._attack_patch())
    restored = type(feature.store)(feature.store.path).snapshot()['bloodmoon']['attack']
    assert (restored['shot_gap_ms'], restored['barrier_guard_ms']) == (25, 12)
    panel.attack_calibrate.setChecked(False)
    assert feature.store.snapshot()['bloodmoon']['attack']['calibrate'] is False
    assert panel.attack_dynamic_lead.isEnabled() and not panel.attack_shot_gap.isEnabled()
    for key, bad in (('calibrate', 1), ('shot_gap_ms', 1001), ('barrier_arrival_ms', -1), ('barrier_battle_ms', 0.5)):
        with pytest.raises(ValueError, match=key):
            feature.store.set_bloodmoon({'attack': {key: bad}})


def test_win_rate_and_relations_persist_and_reach_the_game(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel = feature.panel
    assert feature.store.snapshot()['bloodmoon']['attack']['win_rate'] == 95
    assert panel.attack_win_rate.value() == 95
    relations = feature.store.snapshot()['bloodmoon']['relations']
    assert (relations['default'], relations['priority'], relations['neutral_weight']) == ('enemy', 'weighted', 50)
    assert relations['ally_cover'] is True and relations['ally_threat'] is False
    panel.set_legions([{'id': 30, 'name': '友方阴司', 'members': 12}, {'id': 40, 'name': '', 'members': 3}])
    assert panel.relations_tree.topLevelItemCount() == 2
    combo = panel._relation_combos['30']
    combo.setCurrentIndex(combo.findData('ally'))
    assert feature.store.snapshot()['bloodmoon']['relations']['legions'] == {'30': 'ally'}
    panel._relation_combos['30'].setCurrentIndex(panel._relation_combos['30'].findData('enemy'))
    assert feature.store.snapshot()['bloodmoon']['relations']['legions'] == {}, 'default relation is not stored'
    panel.relation_farm_line.setValue(800)
    assert feature.store.snapshot()['bloodmoon']['relations']['ally_farm_line_wan'] == 800
    panel.attack_win_rate.setValue(90)
    assert feature.store.snapshot()['bloodmoon']['attack']['win_rate'] == 90
    for patch, key in (({'attack': {'win_rate': 100}}, 'win_rate'), ({'relations': {'legions': {'x': 'ally'}}}, '阴司关系'),
                       ({'relations': {'legions': {'1': 'friend'}}}, '阴司关系'), ({'relations': {'neutral_weight': 101}}, '中立权重')):
        with pytest.raises(ValueError, match=key):
            feature.store.set_bloodmoon(patch)


def _match(day, *rows, war='w1', battle=101):
    return {'day': day, 'bTimeId': battle, 'warId': war, 'selfId': 10,
            'rows': [{'id': lid, 'name': name, 'members': 50} for lid, name in rows]}


def _use_day(monkeypatch, day):
    from package.plugin_manager import panels, store
    from package.plugin_manager.features import season
    for module in (panels, store, season):
        monkeypatch.setattr(module, 'beijing_today', lambda: day)


def test_match_result_fills_relations_which_last_only_that_day(app, tmp_path, monkeypatch):
    _use_day(monkeypatch, '2026-12-26')
    transport = FakeTransport()
    feature = build(transport, tmp_path)
    panel = feature.panel
    relations = lambda: feature.store.snapshot()['bloodmoon']['relations']
    poll = lambda: asyncio.run(feature.poll(feature.store.snapshot()))
    sent = lambda: [p for call in transport.calls if isinstance(call, tuple) and call[0] == 'automationConfigure'
                    for p in [call[1]]][-1]['relations']
    names = lambda: [panel.relations_tree.topLevelItem(i).text(1) for i in range(panel.relations_tree.topLevelItemCount())]
    # 总开关没开也能提前读取和设置。
    assert '还没读到' in panel.match_status.text()
    feature.set_match(_match('2026-12-25', (29, '昨天')))
    assert names() == []
    feature.set_match(_match('2026-12-26', (30, '甲'), (40, '乙')))
    assert names() == ['甲', '乙'] and '2 个阴司' in panel.match_status.text()
    combo = panel._relation_combos['30']
    combo.setCurrentIndex(combo.findData('ally'))
    assert (relations()['legions'], relations()['legions_day']) == ({'30': 'ally'}, '2026-12-26')
    # 进场后的人数照常更新，本阴司不进表；重复读到同一份匹配结果不会盖掉。
    panel.set_legions([{'id': 10, 'name': '本阴司', 'members': 9}, {'id': 30, 'name': '甲', 'members': 12}])
    feature.set_match(_match('2026-12-26', (30, '甲'), (40, '乙')))
    combo = panel._relation_combos['30']
    assert names() == ['乙', '甲'] and combo.item.text(2) == '12', '友方不排序，放最后'
    feature.store.set_bloodmoon({'enabled': True})
    poll()
    assert sent()['legions'] == {'30': 'ally'} and 'legions_day' not in sent()
    # 次日：设置、对手表和游戏里的配置一起清空，其余规则保留。
    feature.store.set_bloodmoon({'relations': {'neutral_weight': 30}})
    _use_day(monkeypatch, '2026-12-27')
    stale = feature.store.snapshot()
    asyncio.run(feature.poll(stale))
    assert sent()['legions'] == {} and sent()['neutral_weight'] == 30
    assert (relations()['legions'], relations()['legions_day'], relations()['neutral_weight']) == ({}, '', 30)
    assert names() == [] and '还没读到' in panel.match_status.text()
    # 换了一场：旧对手换掉。
    feature.set_match(_match('2026-12-27', (50, '丙'), war='w2', battle=102))
    assert names() == ['丙']


def test_legion_table_shows_every_legion_without_scrolling(app, tmp_path, monkeypatch):
    _use_day(monkeypatch, '2026-12-26')
    feature = build(FakeTransport(), tmp_path)
    panel, tree = feature.panel, feature.panel.relations_tree
    from package.ui.styles import APP_STYLESHEET
    panel.setStyleSheet(APP_STYLESHEET)
    panel.resize(900, 1800)
    panel.show()
    for count in (3, 7):
        feature.store.set_bloodmoon({'relations': {'legions': {}}})
        feature.set_match(_match('2026-12-26', *((30 + i, f'阴司{i}') for i in range(count))))
        for _ in range(5):
            app.processEvents()
        assert tree.topLevelItemCount() == count
        last = tree.visualItemRect(tree.topLevelItem(count - 1))
        assert tree.verticalScrollBar().maximum() == 0 and last.bottom() < tree.viewport().height() <= last.bottom() + 4
        for combo in panel._relation_combos.values():
            assert combo.height() >= combo.sizeHint().height(), '下拉框里的字不能被裁'


def test_dragging_legions_sets_the_attack_order_for_that_day(app, tmp_path, monkeypatch):
    _use_day(monkeypatch, '2026-12-26')
    transport = FakeTransport()
    feature = build(transport, tmp_path)
    panel, tree = feature.panel, feature.panel.relations_tree
    relations = lambda: feature.store.snapshot()['bloodmoon']['relations']
    rows = lambda: [(tree.topLevelItem(i).text(0), tree.topLevelItem(i).text(1)) for i in range(tree.topLevelItemCount())]
    feature.set_match(_match('2026-12-26', (30, '甲'), (40, '乙'), (50, '丙'), (60, '丁')))
    for lid, value in (('30', 'neutral'), ('60', 'ally')):
        combo = panel._relation_combos[lid]
        combo.setCurrentIndex(combo.findData(value))
    assert rows() == [('≡ 自动', '乙'), ('≡ 自动', '丙'), ('≡ 自动', '甲'), ('不排序', '丁')]
    assert not panel.relation_order_reset.isEnabled()
    tree.move('60', 0)
    assert relations()['order'] == [], '友方不能拖'
    tree.move('30', 0)   # 中立也可以拖到敌对前面
    assert relations()['order'] == ['30', '40', '50'] and relations()['legions_day'] == '2026-12-26'
    assert rows() == [('≡ 1', '甲'), ('≡ 2', '乙'), ('≡ 3', '丙'), ('不排序', '丁')]
    assert [panel._relation_combos[k].currentData() for k in ('30', '40', '60')] == ['neutral', 'enemy', 'ally']
    tree.move('30', 2)
    tree.move('50', 4)   # 已经在最后，拖到末尾不变
    assert relations()['order'] == ['40', '30', '50']
    # 改关系保留顺序；设成友方再改回来仍在原位。
    for value in ('ally', 'enemy'):
        combo = panel._relation_combos['30']
        combo.setCurrentIndex(combo.findData(value))
    assert relations()['order'] == ['40', '30', '50'] and [r[1] for r in rows()] == ['乙', '甲', '丙', '丁']
    feature.store.set_bloodmoon({'enabled': True})
    asyncio.run(feature.poll(feature.store.snapshot()))
    sent = [c[1] for c in transport.calls if isinstance(c, tuple) and c[0] == 'automationConfigure'][-1]['relations']
    assert sent['order'] == ['40', '30', '50']
    panel.relation_order_reset.click()
    assert relations()['order'] == [] and rows()[0][0] == '≡ 自动'
    tree.move('50', 0)
    _use_day(monkeypatch, '2026-12-27')
    asyncio.run(feature.poll(feature.store.snapshot()))
    assert relations()['order'] == [] and rows() == []
    for bad in (['30', '30'], ['x'], '30'):
        with pytest.raises(ValueError, match='攻打顺序'):
            feature.store.set_bloodmoon({'relations': {'order': bad}})


def test_relations_saved_before_dates_count_from_today_and_bad_dates_are_rejected(app, tmp_path, monkeypatch):
    _use_day(monkeypatch, '2026-12-26')
    feature = build(FakeTransport(), tmp_path)
    feature.store.set_bloodmoon({'relations': {'legions': {'30': 'ally'}}})
    asyncio.run(feature.poll(feature.store.snapshot()))
    relations = feature.store.snapshot()['bloodmoon']['relations']
    assert (relations['legions'], relations['legions_day']) == ({'30': 'ally'}, '2026-12-26')
    # 关着插件过夜：第二天打开时旧设置不再显示，也不会带进新设置。
    _use_day(monkeypatch, '2026-12-27')
    panel = BloodmoonPanel(feature.store)
    assert panel.relations_tree.topLevelItemCount() == 0
    panel.set_match(_match('2026-12-27', (40, '乙')))
    panel._relation_combos['40'].setCurrentIndex(panel._relation_combos['40'].findData('neutral'))
    relations = feature.store.snapshot()['bloodmoon']['relations']
    assert (relations['legions'], relations['legions_day']) == ({'40': 'neutral'}, '2026-12-27')
    with pytest.raises(ValueError, match='有效日期'):
        feature.store.set_bloodmoon({'relations': {'legions_day': '今天'}})


def test_match_and_setting_changes_are_logged_for_review(app, tmp_path, monkeypatch, caplog):
    _use_day(monkeypatch, '2026-12-26')
    caplog.set_level('INFO', logger='plugin_manager')
    feature = build(FakeTransport(), tmp_path)
    assert '血月当前设置' in caplog.text
    # 没读到：写明原因，同一原因只记一次。
    for _ in range(3):
        feature.set_match({'why': '还没打开过匹配结果页面', 'bTimeId': 101})
    assert caplog.text.count('还没打开过匹配结果页面') == 1
    # 读到：名单、编号和当时的关系都在一行里。
    feature.set_match(_match('2026-12-26', (30, '甲'), (40, '乙')))
    line = [r.getMessage() for r in caplog.records if '已读取今日血月匹配结果' in r.getMessage()]
    assert len(line) == 1 and '甲' in line[0] and '"id": 40' in line[0] and '"relation": "enemy"' in line[0]
    caplog.clear()
    combo = feature.panel._relation_combos['30']
    combo.setCurrentIndex(combo.findData('ally'))
    changes = [r.getMessage() for r in caplog.records if '血月设置变更' in r.getMessage()]
    assert len(changes) == 1 and '"relations.legions.30": [null, "ally"]' in changes[0]


def test_last_events_are_logged_after_the_master_switch_goes_off(app, tmp_path, caplog):
    caplog.set_level('INFO', logger='plugin_manager')
    transport = FakeTransport()
    feature = build(transport, tmp_path)
    asyncio.run(feature.poll(config()))
    original, batches = transport.season_call, [
        {'ok': True, 'events': [{'seq': 1, 'kind': 'battle_result', 'detail': {'result': '胜'}}], 'cursor': 1},
        {'ok': True, 'events': [{'seq': 2, 'kind': 'automation_stopped', 'detail': {}}], 'cursor': 2},
        {'ok': True, 'events': [], 'cursor': 2}]
    async def call(name, payload=None):
        await original(name, payload)
        return batches.pop(0) if name == 'automationEvents' else {'ok': True}
    transport.season_call = call
    asyncio.run(feature.poll(config(enabled=False)))
    assert 'battle_result' in caplog.text and 'automation_stopped' in caplog.text
    assert feature._event_cursor == 2 and not feature._injected


def test_full_auto_settings_overlay_and_status(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel = feature.panel
    for profile, shown in (('farm', False), ('semi', True)):
        panel.profile.setCurrentIndex(panel.profile.findData(profile))
        assert panel.relations_box.isVisibleTo(panel) is shown and not panel.auto_box.isVisibleTo(panel)
    auto = feature.store.snapshot()['bloodmoon']['auto']
    assert auto == {'seek': True, 'avoid': True, 'revive': True, 'pill_limit': 10, 'min_energy': 30, 'low_energy': 'rebirth',
                    'speed': True, 'storm': True, 'storm_threats': 2, 'storm_kills': 4}
    panel.auto_switches['storm'].setChecked(False)
    panel.auto_storm_threats.setValue(1)
    panel.auto_storm_kills.setValue(6)
    auto = feature.store.snapshot()['bloodmoon']['auto']
    assert (auto['storm'], auto['storm_threats'], auto['storm_kills']) == (False, 1, 6)
    panel.profile.setCurrentIndex(panel.profile.findData('auto'))
    assert feature.store.snapshot()['bloodmoon']['profile'] == 'auto'
    assert panel.auto_box.isVisibleTo(panel) and panel.attack_box.isVisibleTo(panel)
    assert panel.relations_box.isVisibleTo(panel)
    hidden = (panel.speed_box, panel.sub_switches['attack'], panel.attack_hint, panel.attack_limit, panel.attack_lowest_first)
    assert panel.attack_win_rate.isVisibleTo(panel) and not any(w.isVisibleTo(panel) for w in hidden)
    panel.profile.setCurrentIndex(panel.profile.findData('semi'))
    assert all(w.isVisibleTo(panel) for w in hidden)
    panel.profile.setCurrentIndex(panel.profile.findData('auto'))
    panel.auto_switches['speed'].setChecked(False)
    assert feature.store.snapshot()['bloodmoon']['auto']['speed'] is False
    panel.auto_switches['avoid'].setChecked(False)
    panel.auto_min_energy.setValue(25)
    panel.auto_low_energy.setCurrentIndex(panel.auto_low_energy.findData('crash'))
    auto = feature.store.snapshot()['bloodmoon']['auto']
    assert (auto['avoid'], auto['min_energy'], auto['low_energy']) == (False, 25, 'crash')
    feature._display_automation({'stream_id': 'auto', 'overlay_controls': {'seq': 1, 'patch': {'auto': {'pill_limit': 20, 'seek': False, 'storm': True}}},
                                 'auto': {'status': '寻敌 → 3,3', 'pills_used': 10, 'pill_limit': 10, 'manual': True,
                                          'rank': [{'name': '甲', 'relation': 'enemy', 'kills': 9}, {'name': '乙', 'relation': 'neutral', 'kills': 3}]}})
    assert '强攻顺序 甲（敌对，可杀 9） > 乙（中立，可杀 3）' in panel.auto_status.text()
    assert feature.store.snapshot()['bloodmoon']['auto']['storm'] is True
    auto = feature.store.snapshot()['bloodmoon']['auto']
    assert (auto['pill_limit'], auto['seek']) == (20, False)
    assert panel.auto_pill_limit.value() == 20
    assert '复活丹 10/10' in panel.auto_status.text() and '+10' in panel.auto_status.text()
    for patch, key in (({'auto': {'pill_limit': -1}}, '复活丹'), ({'auto': {'low_energy': 'x'}}, '低耐力'), ({'auto': {'storm_kills': 1}}, '可杀人数'), ({'profile': 'x'}, '运行模式')):
        with pytest.raises(ValueError, match=key):
            feature.store.set_bloodmoon(patch)


def test_march_target_and_strike_show_and_can_be_cleared(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel = feature.panel
    assert not panel.strike_clear.isEnabled() and '双击' in panel.strike_label.text()
    feature._display_automation({'stream_id': 'target', 'march_target': {'x': 3, 'y': 7}, 'strike': None})
    assert '(3,7)' in panel.strike_label.text() and '设为强攻' in panel.strike_label.text() and panel.strike_clear.isEnabled()
    feature._display_automation({'stream_id': 'target', 'march_target': {'x': 3, 'y': 7}, 'strike': {'x': 3, 'y': 7}})
    assert '强攻中' in panel.strike_label.text()
    fired = []
    panel.target_clear_requested.connect(lambda: fired.append(True))
    panel.strike_clear.click()
    assert fired == [True]
    feature._display_automation({'stream_id': 'target', 'march_target': None, 'strike': None})
    assert '未设置' in panel.strike_label.text() and not panel.strike_clear.isEnabled()


def test_timing_defaults_and_old_config_upgrade(app, tmp_path):
    store = build(FakeTransport(), tmp_path).store
    attack = store.snapshot()['bloodmoon']['attack']
    assert (attack['lead_ms'], attack['auto_tune'], attack['adaptive_shots']) == (200, True, True)
    assert not [key for key in attack if 'spam' in key]

    def reopen(**changes):
        store.set_bloodmoon({})
        data = json.loads(store.path.read_text(encoding='utf-8-sig')) if store.path.exists() else store.snapshot()
        old = data['bloodmoon']['attack']
        old.pop('timing_rev', None)
        old.update({'revive_spam': True, 'revive_spam_ms': 30, **changes})
        path = tmp_path / 'old.json'
        path.write_text(json.dumps(data), encoding='utf-8')
        return type(store)(path)
    # 旧默认值换成新的，已去掉的复活连发直接忽略；改过的值不动。
    upgraded = reopen(lead_ms=150, auto_tune=False, adaptive_shots=False).snapshot()['bloodmoon']['attack']
    assert (upgraded['lead_ms'], upgraded['auto_tune'], upgraded['adaptive_shots']) == (200, True, True)
    assert 'revive_spam' not in upgraded
    kept = reopen(lead_ms=320, auto_tune=False, adaptive_shots=True)
    assert kept.snapshot()['bloodmoon']['attack']['lead_ms'] == 320
    # 升级后再手动关掉，重启不会被改回来。
    kept.set_bloodmoon({'attack': {'auto_tune': False}})
    assert type(store)(kept.path).snapshot()['bloodmoon']['attack']['auto_tune'] is False


def test_timing_text_summarizes_calibration():
    from package.plugin_manager.features.season import _timing_text
    text = _timing_text({'challenge': {'low': 147, 'high': 161, 'source': 'challenge', 'count': 12},
                         'shots': {'1': {'sent': 10, 'accepted': 6}, '2': {'sent': 4, 'accepted': 3}},
                         'landing_offset_median': 9, 'gap_ms': 19})
    assert text == '落地延迟 147～161ms（挑战，12 个挑战样本）；两发间隔 19ms；第一发 6/10，第二发 3/4；落地偏移中位 9ms'
    text = _timing_text({'challenge': {'low': 147, 'high': 161, 'source': 'challenge', 'count': 12},
                         'shot_modes': {'arrival': 'early', 'guard': 'double'}, 'gap_ms': 19})
    assert text.endswith('；发射方式 到达早单发、守卫结束双发')


@pytest.mark.parametrize('invalid', [0, 1, 'true', None])
def test_dynamic_lead_rejects_non_bool(app, tmp_path, invalid):
    feature=build(FakeTransport(),tmp_path)
    with pytest.raises(ValueError, match='dynamic_lead'):
        feature.store.set_bloodmoon({'attack':{'dynamic_lead':invalid}})


def test_attack_interval_roundtrips_ui_and_store(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    assert feature.store.snapshot()['bloodmoon']['attack']['interval_ms']==200
    feature.panel.attack_interval.setValue(75)
    feature.store.set_bloodmoon(feature.panel._attack_patch())
    restored=PluginConfigStore(feature.store.path)
    assert restored.snapshot()['bloodmoon']['attack']['interval_ms']==75
    assert BloodmoonPanel(restored).attack_interval.value()==75


@pytest.mark.parametrize('invalid', [0,-1,10001,1.5,True,'200',None])
def test_attack_interval_rejects_invalid_config(app, tmp_path, invalid):
    feature=build(FakeTransport(),tmp_path)
    with pytest.raises(ValueError,match='interval_ms'):
        feature.store.set_bloodmoon({'attack':{'interval_ms':invalid}})


def test_configuration_sent_once_and_events_are_low_frequency(app, tmp_path, monkeypatch):
    clock=[1000.0]
    monkeypatch.setattr('time.monotonic',lambda:clock[0])
    transport=FakeTransport();feature=build(transport,tmp_path)
    setting=config(attack={'enabled':True,'interval_ms':75},speed_up={'enabled':True,'interval_seconds':.25})
    for stamp in (1000,1000.1,1000.2,1000.9,1001,1001.1,1002):
        clock[0]=stamp;asyncio.run(feature.poll(setting))
    names=[c[0] for c in transport.calls if isinstance(c,tuple)]
    assert names.count('automationConfigure')==1
    assert names.count('automationEvents')==2
    assert not set(names)&{'attack','speedUp','candidates','march'}
    payload=next(c[1] for c in transport.calls if isinstance(c,tuple) and c[0]=='automationConfigure')
    assert payload['attack']['interval_ms']==75
    assert payload['speed_up']['interval_seconds']==.25
    assert feature.scan_interval_ms==1000


def test_only_relevant_config_changes_are_sent(app, tmp_path):
    transport=FakeTransport();feature=build(transport,tmp_path)
    setting=config(attack={'enabled':True,'lead_ms':400,'dynamic_lead':False})
    asyncio.run(feature.poll(setting))
    setting['bloodmoon']['flag_probe']['top_members']=10
    asyncio.run(feature.poll(setting))
    assert sum(c[0]=='automationConfigure' for c in transport.calls if isinstance(c,tuple))==1
    setting['bloodmoon']['attack']['dynamic_lead']=True
    asyncio.run(feature.poll(setting))
    assert sum(c[0]=='automationConfigure' for c in transport.calls if isinstance(c,tuple))==2


def test_compact_events_update_ui_and_cursor_once(app, tmp_path, caplog):
    transport=FakeTransport();feature=build(transport,tmp_path)
    result={'ok':True,'events':[{'seq':1,'kind':'battle_entered','detail':{'battles':3}}],
        'cursor':1,'battles':3,'attack_status':'已进入战斗','speed_status':'等待行军',
        'attack_latency':{'sample_count':2,'mean_one_way_ms':50.5},'effective_lead_ms':51}
    with caplog.at_level('INFO',logger='plugin_manager'):
        feature._display_automation(result);feature._display_automation(result)
    assert caplog.text.count('battle_entered')==1
    assert feature._battles==3 and feature._event_cursor==1
    assert 'RTT/2：50.5ms' in feature.panel.attack_latency_status.text()
    assert '51ms' in feature.panel.attack_latency_status.text()
    assert feature.panel.attack_status.text()=='已进入战斗'


def test_event_channel_error_never_sends_attacks_or_replays_config(app, tmp_path, monkeypatch):
    clock=[1000.0];monkeypatch.setattr('time.monotonic',lambda:clock[0])
    class BrokenEvents(FakeTransport):
        async def season_call(self,name,payload=None):
            if name=='automationEvents':self.calls.append((name,payload));raise TimeoutError('busy bridge')
            return await super().season_call(name,payload)
    transport=BrokenEvents();feature=build(transport,tmp_path);setting=config(attack={'enabled':True})
    asyncio.run(feature.poll(setting));clock[0]+=1;asyncio.run(feature.poll(setting))
    names=[c[0] for c in transport.calls if isinstance(c,tuple)]
    assert names.count('automationConfigure')==1
    assert not set(names)&{'attack','speedUp','candidates','march'}
    assert feature._automation_config is not None


def test_failed_configuration_is_retried_without_per_action_commands(app, tmp_path):
    transport=FakeTransport(receipts={'automationConfigure':{'ok':False}});feature=build(transport,tmp_path)
    asyncio.run(feature.poll(config(attack={'enabled':True})))
    assert feature._automation_config is None
    transport.receipts['automationConfigure']={'ok':True}
    asyncio.run(feature.poll(config(attack={'enabled':True})))
    assert feature._automation_config is not None
    assert sum(c[0]=='automationConfigure' for c in transport.calls if isinstance(c,tuple))==2


def test_live_config_switch_pushes_without_waiting_for_poll(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    async def scenario():
        feature.store.set_bloodmoon({'enabled':True,'attack':{'enabled':True}})
        await feature.poll(feature.store.snapshot())
        feature.store.set_bloodmoon({'attack':{'enabled':False}})
        await feature._config_task
    asyncio.run(scenario())
    calls=[c[1] for c in feature.transport.calls if isinstance(c,tuple) and c[0]=='automationConfigure']
    assert len(calls)==2 and calls[-1]['attack']['enabled'] is False
    assert calls[0]['controller']==calls[1]['controller']


def test_stop_and_session_reset_discard_configuration_cache(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    asyncio.run(feature.poll(config(attack={'enabled':True},speed_up={'enabled':True})))
    assert feature._automation_config is not None
    asyncio.run(feature.poll(config(enabled=False)))
    assert ('stop',None) in feature.transport.calls and feature._automation_config is None
    feature.reset()
    assert feature._event_cursor==0 and not feature._injected


def test_debug_is_file_only_and_challenges_errors_are_console_visible(app, tmp_path):
    import io,logging
    from package.plugin_manager.logging_setup import start_file_logging
    logger=logging.getLogger('plugin_manager');console=io.StringIO()
    handler=logging.StreamHandler(console);logger.addHandler(handler)
    session=start_file_logging(tmp_path/'runtime.log')
    feature=build(FakeTransport(),tmp_path)
    try:
        feature._display_automation({'events':[
            {'seq':1,'kind':'attack_scan','level':'DEBUG','detail':{'message':'高频扫描详情'}},
            {'seq':2,'kind':'challenge_sent','level':'INFO','detail':{'message':'发起挑战','roleId':2}},
            {'seq':3,'kind':'speed_stopped','level':'ERROR','detail':{'reason':'回包异常导致停止'}}], 'cursor':3})
    finally:
        session.close();logger.removeHandler(handler)
    text=(tmp_path/'runtime.log').read_text(encoding='utf-8')
    assert all(message in text for message in ('高频扫描详情','发起挑战','回包异常导致停止'))
    assert '高频扫描详情' not in console.getvalue()
    assert '发起挑战' in console.getvalue() and '回包异常导致停止' in console.getvalue()
    assert session.file_handler.maxBytes==20*1024*1024 and session.file_handler.backupCount==5


def test_script_log_stream_change_resets_event_cursor(app, tmp_path, caplog):
    feature=build(FakeTransport(),tmp_path)
    feature._event_stream='old';feature._event_cursor=500
    with caplog.at_level('INFO',logger='plugin_manager'):
        feature._display_automation({'stream_id':'new','events':[{'seq':1,'kind':'challenge_sent'}],'cursor':1})
    assert 'challenge_sent' in caplog.text
    assert feature._event_stream=='new' and feature._event_cursor==1


def test_old_waiting_for_role_traces_are_consumed_without_logging(app,tmp_path,caplog):
    feature=build(FakeTransport(),tmp_path)
    waiting='当前没有自己的战场角色（可能还未入场）'
    with caplog.at_level('DEBUG',logger='plugin_manager'):
        feature._display_automation({'events':[
            {'seq':1,'kind':'debug_trace','level':'DEBUG',
             'detail':{'step':'branch.stop','values':{'status':'unavailable','message':waiting}}},
            {'seq':2,'kind':'speed_stopped','level':'ERROR','detail':{'reason':'赶路回执异常'}},
        ], 'cursor':2})
    assert waiting not in caplog.text
    assert '赶路回执异常' in caplog.text
    assert feature._event_cursor==2


def test_overlay_controls_persist_and_update_desktop_widgets_once(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    feature.store.set_bloodmoon({'enabled':True,'attack':{'enabled':True}})
    result={'stream_id':'controls','overlay_controls':{'seq':1,'patch':{
        'attack':{'enabled':False,'lowest_power_first':False},'speed_up':{'enabled':True}}}}
    feature._display_automation(result)
    state=feature.store.snapshot()['bloodmoon']
    assert state['attack']['enabled'] is False and state['attack']['lowest_power_first'] is False
    assert state['speed_up']['enabled'] is True
    assert feature.panel.attack_lowest_first.isChecked() is False
    assert PluginConfigStore(feature.store.path).snapshot()['bloodmoon']==state
    epoch=feature._config_epoch
    feature._display_automation(result)
    assert feature._config_epoch==epoch and feature._overlay_control_seq==1


def test_overlay_ack_is_sent_even_if_requested_value_was_already_saved(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    feature.store.set_bloodmoon({'enabled':True,'attack':{'enabled':False}})
    async def run():
        await feature._sync_automation(feature.store.snapshot()['bloodmoon'])
        feature._display_automation({'stream_id':'controls','overlay_controls':{'seq':2,'patch':{'attack':{'enabled':False}}}})
        await feature._sync_automation(feature.store.snapshot()['bloodmoon'])
    asyncio.run(run())
    calls=[payload for name,payload in feature.transport.calls if name=='automationConfigure']
    assert calls[-1]['control_ack']==2


def test_overlay_patch_accepts_only_boolean_controls_and_resets_ack_for_new_script(app, tmp_path):
    feature=build(FakeTransport(),tmp_path)
    feature._display_automation({'stream_id':'old','overlay_controls':{'seq':4,'patch':{
        'attack':{'enabled':'true','lead_ms':1},'speed_up':{'enabled':True},'enabled':False}}})
    state=feature.store.snapshot()['bloodmoon']
    assert state['attack']['enabled'] is False and state['speed_up']['enabled'] is True
    assert state['attack']['lead_ms']!=1
    feature._display_automation({'stream_id':'new','overlay_controls':{'seq':1,'patch':{'attack':{'lowest_power_first':True}}}})
    assert feature._overlay_control_seq==1 and feature.store.snapshot()['bloodmoon']['attack']['lowest_power_first'] is True

def test_flags_read_only_local_snapshot_and_clear_on_reset(app,tmp_path):
    transport=FakeTransport(flags={'ok':True,'source':'season_map','war_id':'one','groups':[
        {'members':[{'roleId':1,'power':None},{'roleId':2,'power':500,'profile_power':600}]}]})
    feature=build(transport,tmp_path)
    async def run():
        feature.set_probing(True)
        for _ in range(3):
            await feature.probe_once()
        assert [call[0] for call in transport.calls]==['flags']*3
        assert feature._snapshot['groups'][0]['members'][0]['power'] is None
        assert not feature._power_cache
        feature.set_probing(False)
        assert not feature._probing
    asyncio.run(run())


def test_predictive_attack_mode_is_default_and_event_mode_disables_predictive_controls(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel = feature.panel
    assert feature.store.snapshot()['bloodmoon']['attack']['mode'] == 'predictive'
    assert panel.attack_mode.currentData() == 'predictive'
    assert panel.attack_lead.isEnabled() and panel.attack_interval.isEnabled()

    panel.attack_mode.setCurrentIndex(panel.attack_mode.findData('event'))
    assert not panel.attack_lead.isEnabled()
    assert not panel.attack_dynamic_lead.isEnabled()
    assert not panel.attack_interval.isEnabled()
    assert not panel.attack_calibrate.isEnabled()
    assert panel._attack_patch()['attack']['mode'] == 'event'
    assert PluginConfigStore(feature.store.path).snapshot()['bloodmoon']['attack']['mode'] == 'event'

    legacy = feature.store.snapshot()
    del legacy['bloodmoon']['attack']['mode']
    feature.store.path.write_text(json.dumps(legacy), encoding='utf-8')
    restored = PluginConfigStore(feature.store.path)
    assert restored.snapshot()['bloodmoon']['attack']['mode'] == 'predictive'
    assert BloodmoonPanel(restored).attack_mode.currentData() == 'predictive'


@pytest.mark.parametrize('mode', ['invalid', '', None, 1, True, [], {}])
def test_event_attack_mode_rejects_invalid_values(app, tmp_path, mode):
    feature = build(FakeTransport(), tmp_path)
    with pytest.raises(ValueError, match='attack.mode'):
        feature.store.set_bloodmoon({'attack': {'mode': mode}})


def test_event_attack_mode_sent_to_game_configuration(app, tmp_path):
    transport = FakeTransport()
    feature = build(transport, tmp_path)
    settings = feature.store.snapshot()['bloodmoon']
    settings['enabled'] = True
    settings['attack'].update(enabled=True, mode='event')
    asyncio.run(feature._sync_automation(settings))
    calls = [call[1] for call in transport.calls if isinstance(call, tuple) and call[0] == 'automationConfigure']
    assert calls and calls[-1]['attack']['mode'] == 'event'


def test_farm_settings_are_independent_and_execution_is_global(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    panel = feature.panel
    panel.attack_mode.setCurrentIndex(1)
    panel.sub_switches["attack"].setChecked(True)
    panel.profile.setCurrentIndex(1)
    assert panel.attack_box.isHidden() and not panel.farm_box.isHidden()
    assert not panel.timing_toggle.isHidden() and panel.timing.isHidden() and panel.reserve.value() == 1000
    panel.reserve.setValue(1250)
    panel.farm_switches["enabled"].setChecked(True)
    panel.speed_interval.setValue(1.5)
    panel.sub_switches["speed_up"].setChecked(True)
    feature._display_automation({"overlay_controls": {"seq": 1, "patch": {"farm": {"escape": True, "reserve_ms": 4}}}})
    cfg = feature.store.snapshot()["bloodmoon"]
    assert cfg["farm"] == dict(enabled=True, escape=True, march=True, mark=True, interval_seconds=1.5, reserve_ms=1250)
    assert cfg["attack"]["enabled"] and not cfg["speed_up"]["enabled"]
    asyncio.run(feature._sync_automation(cfg))
    payload = next(v for k, v in feature.transport.calls if k == "automationConfigure")
    assert payload["execution"] == "predictive" and payload["profile"] == "farm"
    panel.profile.setCurrentIndex(0)
    assert panel.speed_interval.value() == 0 and not panel.attack_box.isHidden()
    assert panel.attack_mode.currentData() == "predictive"
    panel.attack_mode.setCurrentIndex(0)
    assert panel.timing.isHidden()
    panel.profile.setCurrentIndex(1)
    assert panel.reserve.value() == 1250 and panel.speed_interval.value() == 1.5
    for bad in ({"profile": "bad"}, {"farm": {"reserve_ms": -1}}, {"farm": {"march": 1}}):
        with pytest.raises(ValueError):
            feature.store.set_bloodmoon(bad)


def test_fixed_power_cap_fills_once_per_role(app, tmp_path):
    feature = build(FakeTransport(), tmp_path)
    for role, power, expected in [(11, 100000, 10), (11, 200000, 10), (22, 300000, 30), (11, 400000, 10)]:
        feature._display_automation(dict(self_id=role, self_power=power))
        assert feature.panel.attack_limit.value() == expected
    feature.panel.attack_limit.setValue(7)
    feature._display_automation(dict(self_id=22, self_power=800000))
    feature._display_automation(dict(self_id=11, self_power=900000))
    assert feature.panel.attack_limit.value() == 7
