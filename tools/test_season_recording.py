"""血月整场录制：合并规则、回放生成、落盘与拉取流程、配置与面板。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from package.plugin_manager.season_recording import RecordingWriter, SeasonRecordingFeature, list_recordings
from package.plugin_manager.season_recording_replay import build_from_directory, build_replay, load_events, merge
from package.plugin_manager.store import PluginConfigStore


@pytest.fixture(autouse=True)
def no_local_game_art(tmp_path_factory, monkeypatch):
    # 本机可能下载过游戏素材；测试不依赖它，也不为内嵌素材花时间。
    empty = tmp_path_factory.mktemp('no_assets')
    monkeypatch.setenv('E0E1_SEASON_ASSETS', str(empty))
    from package.plugin_manager import season_map_art
    monkeypatch.setattr(season_map_art, 'ASSET_DIR', empty)


def test_replay_art_uses_tmx_layers_and_building_prefabs(tmp_path):
    from PIL import Image
    from package.plugin_manager.season_map_art import replay_art
    assets = tmp_path / 'assets'
    (assets / 'tmx').mkdir(parents=True)
    (assets / 'png').mkdir()
    for name in ('dm', 'zy'):
        Image.new('RGBA', (180, 260), (10, 20, 30, 255)).save(assets / 'png' / f'map01__{name}.png')
    (assets / 'tmx' / 'map01__map01.tmx').write_text('''<?xml version="1.0"?>
<map orientation="hexagonal" width="2" height="2" tilewidth="180" tileheight="130">
 <properties><property name="tileUiOffsetY" type="int" value="-12"/></properties>
 <tileset firstgid="1" name="ground"><tile id="0"><image width="180" height="260" source="dm.png"/></tile></tileset>
 <tileset firstgid="2" name="building"><tile id="0"><properties><property name="type" type="int" value="2"/></properties><image width="180" height="260" source="zy.png"/></tile>
  <tile id="1"><properties><property name="type" type="int" value="1"/></properties><image width="180" height="260" source="zy.png"/></tile></tileset>
 <layer name="ground"><data encoding="csv">1,1,1,1</data></layer>
 <layer name="building"><data encoding="csv">2,0,0,3</data></layer>
 <layer name="data"><data encoding="csv">1,1,1,1</data></layer>
</map>''', encoding='utf-8')
    art = replay_art(assets, tmp_path, 'map01/map01', build_id=1)
    layers = {layer['layer']: layer for layer in art['layers']}
    assert layers['ground']['lower'] and len(layers['ground']['cells']) == 4
    # 没渲染精灵图时不挂预制体，建筑照画静态图；营地（类型 1）在组 1 本来就是静态图
    assert art['prefabs'] == {} and len(layers['building']['cells']) == 2
    assert art['tileUiOffsetY'] == -12 and all(entry[0].startswith('data:image/webp') for entry in art['images'])


def test_rebuild_picks_up_new_assets_without_reloading_events(tmp_path, monkeypatch):
    from package.plugin_manager import season_recording_replay as replay
    from package.plugin_manager import season_map_art
    folder = tmp_path / 'season_recordings' / 'session'
    folder.mkdir(parents=True)
    (folder / 'events.jsonl').write_text('', encoding='utf-8')
    monkeypatch.setattr(replay, 'build_replay', lambda events: {'geometry': {'mapResId': 'map01/map01'}})
    assert 'art' not in replay._base_replay(folder)
    monkeypatch.setattr(replay, 'build_replay', lambda events: pytest.fail('重复解析录制'))
    assets = tmp_path / 'season_assets'
    (assets / 'tmx').mkdir(parents=True)
    (assets / 'tmx' / 'map01__map01.tmx').write_text(
        '<map width="1" height="1" tilewidth="1" tileheight="1">'
        '<tileset firstgid="1" name="ground"><tile id="0"><image width="1" height="1" source="tile.png"/>'
        '</tile></tileset><layer name="ground"><data encoding="csv">1</data></layer></map>', encoding='utf-8')
    assert 'art' not in replay._base_replay(folder)
    from PIL import Image
    (assets / 'png').mkdir()
    tile = assets / 'png' / 'map01__tile.png'
    Image.new('RGB', (1, 1), 'blue').save(tile)
    # 发行包排除 Pillow，原图仍能嵌进回放。
    with monkeypatch.context() as m:
        m.setitem(sys.modules, 'PIL', None)
        art = replay._base_replay(folder)['art']
        assert art['images'][0][0].startswith('data:image/png;base64,')
    assert replay._base_replay(folder)['art']['images'][0][0].startswith('data:image/webp;base64,')
    assert not (season_map_art.ASSET_DIR / 'tmx').exists()


def test_merge_follows_game_patch_rules():
    state = {'roles': {'1': {'name': 'a', 'state': 1, 'position': {'x': 1, 'y': 2}}, '2': {'name': 'b'}}, 'list': [1, 2]}
    merge(state, {'roles': {'1': {'state': 2, 'position': {'x': 5}}, '2': None, '3': {'name': 'c'}}, 'list': [9]})
    assert state == {'roles': {'1': {'name': 'a', 'state': 2, 'position': {'x': 5, 'y': 2}}, '3': {'name': 'c'}}, 'list': [9]}


@pytest.fixture(scope='module')
def recorded(tmp_path_factory):
    folder = tmp_path_factory.mktemp('rec')
    subprocess.run(['node', 'tools/test_season_recorder.cjs', str(folder / 'events.jsonl')], cwd=ROOT, check=True,
                   capture_output=True)
    return folder


def test_replay_reconstructs_battlefield_from_recorder_output(recorded):
    replay = build_replay(load_events(recorded / 'events.jsonl'))
    assert replay['meta']['cfg']['mapResId'] == 'map02/map02c'
    assert replay['geometry']['width'] == 3
    assert replay['legions']['L1']['name'] == '甲'
    # 行军被记录为一段 4 秒的移动；占领与击杀进入事件流。
    assert [m[0] for m in replay['moves']] == ['R1']
    assert replay['moves'][0][2] - replay['moves'][0][1] == pytest.approx(4.0)
    texts = [e[2] for e in replay['events']]
    assert any('甲 占领 金鼎' in t for t in texts)
    assert any('我（甲） 击杀玩家 +1' in t for t in texts)
    assert any('敌（乙） 阵亡' in t for t in texts)
    assert any(t.startswith('PVP战斗结束') for t in texts)
    assert any('离开战场' in t for t in texts)
    l1 = next(s for s in replay['stats'] if s['id'] == 'L1')
    assert l1['score'] == 120 + 7 and l1['kills'] == 1 and l1['buildings'] == 1
    assert replay['coverage']['原始gzip包'] == 1


def test_build_from_directory_writes_html_and_summary(recorded):
    path = build_from_directory(recorded)
    html = path.read_text(encoding='utf-8')
    assert path.name == 'replay.html' and '<canvas id="map"' in html and '突围赛' in html
    assert '</script' not in html.split('const D=', 1)[1].split(';\n// 阴司色', 1)[0]
    summary = json.loads((recorded / 'summary.json').read_text(encoding='utf-8'))
    assert summary['duration'] > 300
    rows = list_recordings(recorded.parent)
    assert any(row['folder'] == recorded and row['done'] for row in rows)


def test_truncated_last_line_is_ignored(tmp_path):
    (tmp_path / 'events.jsonl').write_text('{"seq":1,"sid":"S","kind":"session","wall":1,"st":0,"data":"{}"}\n{"seq":2,', encoding='utf-8')
    assert len(load_events(tmp_path / 'events.jsonl')) == 1


class FakeTransport:
    connected = True

    def __init__(self, batches):
        self.batches, self.calls = list(batches), []

    async def season_record(self, op, payload=None):
        self.calls.append((op, dict(payload or {})))
        if op == 'configure':
            return {'ok': True, 'instance': 'I1', 'enabled': payload['enabled'], 'recording': False}
        events = self.batches.pop(0) if self.batches else []
        return {'ok': True, 'instance': 'I1', 'events': events, 'more': False, 'recording': bool(events)}


class FakeState:
    installed = 'resident-1'


class FakePanel:
    def __init__(self):
        self.status, self.messages, self.refreshed = None, [], 0

    def set_recording_status(self, status):
        self.status = status

    def set_recording_message(self, text):
        self.messages.append(text)

    def refresh_recordings(self):
        self.refreshed += 1


def test_disable_drains_trailing_events_and_acknowledges_before_idle(tmp_path):
    transport = FakeTransport([[], [{'seq':1,'sid':'S1','kind':'session','wall':1000,
                                     'data':json.dumps({'warId':'W9'})}]])
    feature = SeasonRecordingFeature(transport, FakeState(), FakePanel(), root=tmp_path)

    async def run():
        await feature.poll({'bloodmoon':{'recording':{'enabled':True}}})
        await feature.poll({})
        await feature.poll({})
        assert transport.calls[-1] == ('pull', {'ack':1,'instance':'I1'})
        count = len(transport.calls)
        await feature.poll({})
        assert len(transport.calls) == count

    asyncio.run(run())


def test_feature_pulls_acks_writes_and_builds_replay(tmp_path):
    def ev(seq, kind, **extra):
        return {'seq': seq, 'sid': 'S1', 'kind': kind, 'wall': 1_000 + seq * 1000, 'st': 0, 'size': 10, **extra}
    batches = [[ev(1, 'session', data=json.dumps({'warId': 'W9'})), ev(2, 'keyframe', data=json.dumps({'roles': {}}))],
               [ev(3, 'patch', data=json.dumps({'roles': {'1': {'name': 'x', 'state': 1}}})), ev(4, 'end', reason='left')]]
    transport, panel = FakeTransport(batches), FakePanel()
    feature = SeasonRecordingFeature(transport, FakeState(), panel, root=tmp_path)
    config = {'bloodmoon': {'recording': {'enabled': True}}}

    async def run():
        await feature.poll(config)
        feature.next_pull = 0
        await feature.poll(config)
        await asyncio.gather(*feature.jobs)
    asyncio.run(run())
    pulls = [payload for op, payload in transport.calls if op == 'pull']
    assert pulls[0] == {'ack': 0, 'instance': None}
    assert pulls[1] == {'ack': 2, 'instance': 'I1'}
    folders = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert len(folders) == 1 and folders[0].name.endswith('_W9')
    assert len((folders[0] / 'events.jsonl').read_text(encoding='utf-8').splitlines()) == 4
    assert (folders[0] / 'replay.html').exists()
    assert panel.refreshed == 1 and panel.status['ok']


def test_disabled_recording_never_injects(tmp_path):
    transport = FakeTransport([])
    feature = SeasonRecordingFeature(transport, FakeState(), None, root=tmp_path)
    asyncio.run(feature.poll({'bloodmoon': {'recording': {'enabled': False}}}))
    assert transport.calls == []


def test_store_accepts_only_boolean_recording_switch(tmp_path):
    store = PluginConfigStore(tmp_path / 'config.json')
    assert store.snapshot()['bloodmoon']['recording'] == {'enabled': False}
    store.set_bloodmoon({'recording': {'enabled': True}})
    assert PluginConfigStore(tmp_path / 'config.json').snapshot()['bloodmoon']['recording']['enabled'] is True
    for bad in ({'enabled': 1}, {'enabled': True, 'path': 'x'}):
        with pytest.raises(ValueError, match='recording'):
            store.set_bloodmoon({'recording': bad})


def test_panel_switches_live_in_groups_and_save_instantly(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from package.plugin_manager.panels import BloodmoonPanel
    store = PluginConfigStore(tmp_path / 'config.json')
    panel = BloodmoonPanel(store)
    assert panel.sub_switches['speed_up'].parent() is panel.speed_box
    assert panel.sub_switches['attack'].parent() is panel.attack_box
    assert not hasattr(panel, 'attack_save')
    panel.attack_interval.setValue(90)
    assert store.snapshot()['bloodmoon']['attack']['interval_ms'] == 90
    panel.speed_interval.setValue(0.75)
    assert store.snapshot()['bloodmoon']['speed_up']['interval_seconds'] == 0.75
    panel.record_enabled.setChecked(True)
    assert store.snapshot()['bloodmoon']['recording']['enabled'] is True
    assert '录制待命' in panel.master_status.text()
    panel.set_recording_status({'ok': True, 'enabled': True, 'recording': True, 'session': {'warId': 'W1', 'geometry': True}, 'buffered': 3})
    assert '录制中' in panel.record_status.text() and '正在录制' in panel.master_status.text()
    store.set_bloodmoon({'attack': {'interval_ms': 120}})
    assert panel.attack_interval.value() == 120
    assert store.snapshot()['bloodmoon']['attack']['interval_ms'] == 120
    del app


@pytest.mark.parametrize('mode,legions', [('突围赛', 4), ('段位赛', 8)])
def test_mock_generator_builds_a_full_replay(tmp_path, mode, legions):
    subprocess.run([sys.executable, 'tools/season_recording_mock.py', str(tmp_path), '--minutes', '6', '--mode', mode],
                   cwd=ROOT, check=True, capture_output=True)
    summary = json.loads((tmp_path / 'summary.json').read_text(encoding='utf-8'))
    assert len(summary['stats']) == legions and summary['coverage']['行军'] > 0
    assert summary['meta']['cfg']['legionNum'] == legions
    assert (tmp_path / 'replay.html').exists()


def test_duels_from_report_cache_and_building_queue(tmp_path):
    """玩家对战战报按 battleId 去重接进回放；建筑队列按差量记录，ISO 时间字段能解析。"""
    import sqlite3
    from package.plugin_manager.season_recording_replay import attach_duels
    base = 1_797_000_000_000
    iso = lambda ms: __import__('datetime').datetime.fromtimestamp(ms / 1000, __import__('datetime').timezone.utc).isoformat().replace('+00:00', 'Z')
    war = {'id': 'W9', 'legions': {'1': {'name': 'A'}, '2': {'name': 'B'}},
           'roles': {'100001': {'name': 'a', 'lId': 1, 'state': 1, 'position': {'x': 1, 'y': 1}},
                     '100002': {'name': 'b', 'lId': 2, 'state': 1, 'position': {'x': 1, 'y': 1}}},
           'buildings': {'1_1': {'bType': 2, 'position': {'x': 1, 'y': 1}, 'ownerId': 1, 'curHP': 10, 'maxHP': 10,
                                 'members': {'100001': {'enTime': iso(base + 1000)}}, 'battleInfo': {}}},
           'moveInfos': {'100002': {'start': iso(base + 500), 'arrive': iso(base + 3000), 'from': {'x': 0, 'y': 0}, 'to': {'x': 1, 'y': 1}}}}
    events = [
        {'seq': 1, 'sid': 'S', 'kind': 'session', 'wall': base, 'st': base, 'data': json.dumps({'warId': 'W9'})},
        {'seq': 2, 'sid': 'S', 'kind': 'keyframe', 'wall': base, 'st': base, 'data': json.dumps(war)},
        {'seq': 3, 'sid': 'S', 'kind': 'patch', 'wall': base + 4000, 'st': base + 4000, 'data': json.dumps(
            {'buildings': {'1_1': {'members': {'100002': {'enTime': iso(base + 3000)}},
                                   'battleInfo': {'100002': {'tId': 100001, 'startTime': iso(base + 3500)}}}}})},
    ]
    replay = build_replay(events)
    assert replay['moves'][0][1:3] == [0.5, 3.0]                   # ISO 行军时间不再被丢弃
    rows = replay['queueTrack']['1_1']
    assert rows[0][1] == [['100001', 1.0]] and rows[-1][1] == [['100002', 3.0]] and rows[-1][3] == [['100002', '100001', 3.5]]
    db_path = tmp_path / 'season_reports.sqlite3'
    db = sqlite3.connect(db_path)
    db.execute('CREATE TABLE reports(account TEXT, key TEXT, payload TEXT)')
    duel = {'battleId': 7, 'time': base + 9000, 'winRoleId': 100002, 'buildingId': 2,
            'roleInfo': {'roleId': 100002}, 'tarRoleInfo': {'roleId': 100001}}
    for role in ('100001', '100002'):  # 两个人的战报里都有同一场，按 battleId 去重
        db.execute('INSERT INTO reports VALUES(?,?,?)', ('acc', f'W9:{role}:players', json.dumps({'rows': [duel]})))
    db.execute('INSERT INTO reports VALUES(?,?,?)', ('acc', 'OTHER:100001:players', json.dumps({'rows': [dict(duel, battleId=8)]})))
    db.commit(); db.close()
    assert attach_duels(replay, db_path) == 1
    assert replay['duels'] == [[9.0, '100002', '100001', '100002', 2]]


def test_legion_score_adds_held_building_points():
    from package.plugin_manager.season_recording_replay import legion_score_track
    out, last = legion_score_track({'A': [[0, 5]], 'B': [[0, 0]]},
                                   {'g': [[1, 'A'], [3, 'B']], 'y': [[2, 'A']]},
                                   {'g': {'type': 4}, 'y': {'type': 6}})
    assert [r[1] for r in out['A']] == [5, 12, 27, 20]
    assert last == {'A': 20, 'B': 7}
