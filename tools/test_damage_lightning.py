"""新版双分数 PVP 的分析与报告：天雷、最终增伤下限、伤害吸收、鬼仆共生、结束原因。"""
import json
import subprocess
from pathlib import Path

import pytest

from package.plugin_manager.damage_report import write_outputs
from package.plugin_manager.damage_report.analysis import Catalog, analyze_recording, final_floor


@pytest.fixture(scope='module')
def recordings():
    root = Path(__file__).resolve().parents[1]
    return json.loads(subprocess.check_output(['node', 'tools/test_damage_lightning.cjs', '--json'], cwd=root))


@pytest.mark.parametrize('name', ['friend', 'season', 'timeup', 'line'])
def test_scores_and_damage_match_the_game(recordings, name):
    data = analyze_recording(recordings[name])
    pvp, final = data['pvp'], recordings[name]['pvp']['final']
    assert pvp['derivedSelfScore'] == pytest.approx(final['selfScore'])
    assert pvp['derivedOtherScore'] == pytest.approx(final['otherScore'])
    assert pvp['finalSelfScore'] == final['selfScore']
    # 天雷不混入技能伤害；最后不足一秒的伤害也进曲线。
    for side, key in (('self', 'selfDmg'), ('other', 'otherDmg')):
        assert sum(row[key] for row in pvp['derived']) == final[side + 'Boss']
        # 到时结束发生在时钟信号里，同一帧随后的那一击只进伤害事件。
        assert 0 <= data[side]['bossDamage'] - final[side + 'Boss'] <= 30
        assert name == 'line' or len(data[side]['lightning']) == 4


@pytest.mark.parametrize('name', ['timeup', 'line'])
def test_old_swapped_recording_gets_its_last_second_back(recordings, name):
    data = json.loads(json.dumps(recordings[name]))
    data['pvp']['samples'].pop()
    pvp, final = analyze_recording(data)['pvp'], data['pvp']['final']
    assert pvp['derived'][-1]['sec'] == int(final['t']) and not pvp['derived'][-1].get('partial')
    assert pvp['derivedSelfScore'] == pytest.approx(final['selfScore'])


def test_factors_use_new_floor_absorb_and_symbiosis(recordings):
    data = analyze_recording(recordings['season'])
    row = data['self']['factorRows'][0]
    assert row['factors']['final'] == 1 and row['factors']['absorb'] == pytest.approx(.33)
    assert row['parts']['absorb'] == [{'side': 'target', 'key': 142, 'value': -.67}]
    assert {'side': 'target', 'key': 141, 'value': -.1} in row['parts']['damage']
    assert {r['cat'] for r in data['self']['skills'] if r['skillId'] == 361240} == {'pet'}
    symbiosis = next(r for r in data['self']['factorRows'] if r['skillId'] == 361240)
    keys = [p.get('key') for p in symbiosis['parts']['skillType']]
    assert 131 not in keys and 115 in keys  # 共生只在统计上算鬼仆，公式里不吃鬼仆增伤


def test_old_recordings_keep_old_floor():
    assert final_floor({}, {}, 20) == .25
    assert final_floor({}, {'opponentFinalRed': .1}, 20) == 1
    assert final_floor({'finalFloor': .25}, {}, 18) == .25


def test_ending_reason(recordings):
    assert analyze_recording(recordings['season'])['pvp']['ending'] == 'death'
    assert analyze_recording(recordings['cut'])['pvp']['ending'] == 'interrupted'


def test_xuanming_buff_source(recordings):
    assert [r['name'] for r in Catalog(recordings['season']['catalog']).roots(342050)] == ['霜羽']


def test_report_contains_lightning(recordings, tmp_path):
    html = next(p for p in write_outputs(recordings['season'], tmp_path, 'x') if p.suffix == '.html').read_text(encoding='utf-8')
    assert '天雷扣血' in html and '"lightning":[{"index":0' in html
