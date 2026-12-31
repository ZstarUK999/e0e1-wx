"""三尸自动合成的状态机与日志测试：不连微信，用假 transport 驱动。"""

from __future__ import annotations

import asyncio
import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from package.daily_tasks.scheduler import ExecutionUncertain, RetryableTaskError
from package.plugin_manager.desire_report import load_records
from package.plugin_manager.features import desire as mod


class State:
    closing = False
    installed = True
    stop_operation = False


class Panel:
    def __init__(self):
        self.status = ''
        self.stats = ''
        self.message = ''
        self.running = False
        self.report = None

    def set_ready(self, value): pass
    def set_running(self, value): self.running = bool(value)
    def set_status(self, text): self.status = text
    def set_stats(self, text): self.stats = text
    def set_message(self, text): self.message = text
    def set_report_path(self, path): self.report = path


class Store:
    def __init__(self, config): self.config = config
    def snapshot(self): return {'desire': self.config}


class Transport:
    """按脚本返回回执；合成会真的扣减库存，成功后往上一档加一件。"""

    def __init__(self, counts, outcomes):
        self.counts = dict(counts)
        self.outcomes = list(outcomes)
        self.calls = []
        self.raises = []
        self.on_compose = None
        self.feature = None
        self.one_click = False

    def direct(self):
        """照游戏的一键放入：品质最低优先，同品质种类编号大的优先。"""
        ready = [(q, -t) for (t, q), c in self.counts.items() if c >= 2]
        return {'type': -min(ready)[1], 'quality': min(ready)[0]} if self.one_click and ready else None

    def groups(self):
        return [{'type': t, 'quality': q, 'count': c, 'distinct': c, 'pairs': c // 2}
                for (t, q), c in sorted(self.counts.items()) if c > 0]

    async def call(self, op, payload=None):
        self.calls.append((op, payload))
        if op == 'desire_bag_stats':
            return {'confirmed': True, 'groups': self.groups(), 'direct': self.direct(), 'rates': [],
                    'qualityNames': {1: '白', 2: '蓝', 3: '紫'}, 'typeCodes': {}}
        if op in ('desire_compose_open', 'desire_compose_preview_all', 'desire_compose_close', 'home'):
            return {'confirmed': True}
        if op == 'desire_compose_probe':
            return {'confirmed': True}
        if op == 'desire_compose_once':
            if self.raises:
                raise self.raises.pop(0)
            t, q = payload['type'], payload['quality']
            if payload.get('direct'):
                assert self.direct()['quality'] == q
                t = self.direct()['type']
            self.counts[(t, q)] = self.counts.get((t, q), 0) - 2
            won = bool(self.outcomes.pop(0)) if self.outcomes else False
            if won:
                self.counts[(t, q + 1)] = self.counts.get((t, q + 1), 0) + 1
            if self.on_compose:
                self.on_compose(self.feature)
            return {'confirmed': True, 'success': won, 'type': t, 'quality': q,
                    'itemIds': [101, 101], 'sameUuid': False, 'ratio': 30.0,
                    'returned': 1, 'items': 1, 'groups': self.groups(), 'direct': self.direct()}
        raise AssertionError('未知操作 ' + op)

    def composed(self):
        return [p['quality'] for op, p in self.calls if op == 'desire_compose_once' and p]


def config(**overrides):
    base = {'kind': 1, 'start_quality': 1, 'max_material_quality': 3,
            'fail_limits': {'1': 2, '2': 2, '3': 2}, 'max_attempts': 50, 'expected_rate': 30.0}
    base.update(overrides)
    return base


@pytest.fixture
def feature(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, 'LOG_PATH', tmp_path / 'desire_compose.csv')
    monkeypatch.setattr(mod, 'REPORT_DIR', tmp_path)
    def make(counts, outcomes, **cfg):
        transport = Transport(counts, outcomes)
        f = mod.DesireFeature(transport, State(), Panel(), Store(config(**cfg)))
        transport.feature = f
        return f, transport
    return make


def rows(path):
    if not Path(path).exists():
        return []
    with Path(path).open(encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file))


def test_escalates_after_consecutive_failures(feature):
    f, t = feature({(4, 1): 10}, [False, False])
    asyncio.run(f.run_batch())
    assert t.composed()[0] == 1, '从最低档起步'
    assert len(t.composed()) >= 2, '连败到上限后升档，之后还要回最低档继续'


def test_success_after_failure_limit_returns_to_lowest_tier(feature):
    f, t = feature({(4, 1): 6, (4, 2): 4}, [False, True, True],
                   fail_limits={'1': 1}, max_attempts=3)
    asyncio.run(f.run_batch())
    assert t.composed() == [1, 2, 1]


def test_success_after_skipping_empty_tier_rechecks_lower_stock(feature):
    f, t = feature({(9, 1): 2, (9, 2): 6}, [True, True, True], kind=6, max_attempts=3)

    def sync_inventory(_):
        if t.composed() == [1, 2]:
            t.counts[(9, 1)] = 2

    t.on_compose = sync_inventory
    asyncio.run(f.run_batch())
    assert t.composed() == [1, 2, 1]


def test_native_action_opens_preview_without_auto_composing(feature):
    f, t = feature({(9, 1): 6}, [], kind=6)
    asyncio.run(f.handle('native_preview', {}))
    assert t.calls == [('desire_compose_preview_all', None)]
    assert '请在游戏内核对材料并确认' in f.panel.message


@pytest.mark.parametrize(('kind', 'type_id'), [(4, 7), (5, 8), (6, 9)])
def test_artifact_kind_reuses_quality_ladder_without_mixing_types(feature, tmp_path, kind, type_id):
    other_type = 7 if type_id != 7 else 8
    f, t = feature({(4, 1): 6, (other_type, 1): 4, (type_id, 1): 2, (type_id, 2): 2},
                   [False, True], kind=kind, fail_limits={'1': 1, '2': 2})
    asyncio.run(f.run_batch())
    assert ('desire_compose_open', {'kind': kind}) in t.calls
    assert [(payload['type'], payload['quality']) for op, payload in t.calls
            if op == 'desire_compose_once'] == [(type_id, 1), (type_id, 2)]
    records = load_records(tmp_path / 'desire_compose.csv')
    assert [(row['kind'], row['type']) for row in records] == [(kind, type_id), (kind, type_id)]


def test_success_resets_the_streak(feature):
    f, t = feature({(4, 1): 10}, [False, True, False, True, False, False])
    asyncio.run(f.run_batch())
    assert t.composed()[:4] == [1, 1, 1, 1], '失败后成功会清零连败，留在同一品质档'


def test_skips_quality_without_two_items(feature):
    f, t = feature({(4, 1): 1, (4, 2): 4}, [False, False])
    asyncio.run(f.run_batch())
    assert t.composed() == [2, 2], '不足两件直接跳到下一档'


def test_material_ceiling_stops_the_batch(feature):
    f, t = feature({(4, 1): 0, (4, 2): 10, (4, 3): 10}, [False, False], max_material_quality=2)
    asyncio.run(f.run_batch())
    assert 3 not in t.composed(), '超过最高材料品质就不该再合'


def test_stop_halts_the_batch(feature):
    f, t = feature({(4, 1): 10}, [False] * 10)
    def stop_after_two(_feature):
        if len(t.composed()) >= 2:
            _feature._stop = True
    t.on_compose = stop_after_two
    asyncio.run(f.run_batch())
    assert len(t.composed()) == 2
    assert '已请求停止' in f.panel.status


def test_uncertain_receipt_aborts_immediately(feature):
    f, t = feature({(4, 1): 10}, [True] * 10)
    t.raises = [ExecutionUncertain('回执缺失')]
    asyncio.run(f.run_batch())
    assert len(t.composed()) == 1, '结果未知必须立刻停，绝不重试或重放'
    assert '结果未知' in f.panel.status


def test_repeated_rejections_abort_without_logging(feature, tmp_path):
    f, t = feature({(4, 1): 10}, [True] * 10)
    t.raises = [RetryableTaskError('未获准')] * 3
    asyncio.run(f.run_batch())
    assert len(t.composed()) == 3
    assert rows(tmp_path / 'desire_compose.csv') == [], '被拒绝的操作没有发生，不该写日志'
    assert '未获准' in f.panel.status


def test_seq_is_global_and_batch_increments(feature, tmp_path):
    f, t = feature({(4, 1): 2}, [True])
    asyncio.run(f.run_batch())
    f2, t2 = feature({(4, 1): 2}, [True])
    asyncio.run(f2.run_batch())
    data = rows(tmp_path / 'desire_compose.csv')
    assert [r['seq'] for r in data] == ['0', '1'], '次数序号全局累计，跨批次不归零'
    assert [r['batch'] for r in data] == ['0', '1'], '每开始一批批次号 +1'
    assert data[0]['quality_name'] == '白'
    assert data[0]['success'] == '1'


def test_report_html_has_no_placeholder(feature, tmp_path):
    f, t = feature({(4, 1): 10}, [True, False, False, True])
    asyncio.run(f.run_batch())
    f.write_report()
    assert f.panel.report is not None
    html = Path(f.panel.report).read_text(encoding='utf-8')
    assert '__PAYLOAD__' not in html
    assert '连续失败次数分布' in html


def test_failure_gaps_counts_failures_between_successes():
    from package.plugin_manager.desire_report import failure_gaps
    rows = [{'ok': 0}, {'ok': 0}, {'ok': 1}, {'ok': 0}, {'ok': 1}, {'ok': 0}, {'ok': 0}]
    gaps, trailing = failure_gaps(rows)
    assert gaps == [2, 1], '每次成功结束一段，段内是这段之前的失败次数'
    assert trailing == 2, '末尾未结束的连败单独返回，不进分布'


def test_summary_rate_and_gaps():
    from package.plugin_manager.desire_report import summarize
    rows = [{'ok': 1}, {'ok': 0}, {'ok': 0}, {'ok': 1}]
    s = summarize(rows)
    assert s['n'] == 4 and s['ok'] == 2 and s['rate'] == 0.5
    assert s['gaps'] == 2 and s['max_gap'] == 2 and s['trailing'] == 0


def test_daily_automation_stop_flag_does_not_halt_a_manual_batch(feature):
    """日常自动化总开关默认关闭时 state.stop_operation 是 True，不能把手动批次也停掉。"""
    f, t = feature({(4, 1): 4}, [True])
    f.state.stop_operation = True
    asyncio.run(f.run_batch())
    assert len(t.composed()) >= 1, '手动发起的批次不受日常调度器的停止信号影响'


def test_nothing_to_compose_never_opens_the_ui(feature):
    f, t = feature({(4, 1): 1}, [True])
    asyncio.run(f.run_batch())
    assert not any(op == 'desire_compose_open' for op, _ in t.calls), '没得合就不该进三尸界面'
    assert '没有可合成的三尸' in f.panel.status


def test_failed_compose_does_not_bounce_home_mid_batch(feature):
    """合成失败时不能自动回主界面——那会把整批打断，表现就是"进一下又退回来"。"""
    f, t = feature({(4, 1): 6}, [True, True])
    t.raises = [RetryableTaskError('未获准')]
    asyncio.run(f.run_batch())
    assert not any(op == 'home' for op, _ in t.calls), '合成失败不该自动 home'
    assert len(t.composed()) >= 2, '一次未获准应换档继续，而不是整批中止'


def _types(t):
    return [p['type'] for op, p in t.calls if op == 'desire_compose_once' and p]


def test_heart_is_used_on_the_last_chance_of_a_tier(feature):
    """本档最后一次机会时，有心就用心；其余时候先用凡。kinds[0]=心(1)，kinds[1]=凡(4)。"""
    f, t = feature({(1, 1): 4, (4, 1): 4}, [False, False])
    asyncio.run(f.run_batch())
    assert _types(t)[0] == 4, '非最后机会先用凡'
    assert _types(t)[1] == 1, '最后一次机会改用核心'


def test_heart_is_used_at_the_last_chance_when_ordinary_runs_out(feature):
    f, t = feature({(1, 1): 4}, [False, False])
    asyncio.run(f.run_batch())
    assert _types(t)[0] == 1, '凡不够时才在本档最后一次机会动心'


def test_poll_does_not_query_the_bag_every_tick(feature):
    """库存不按秒轮询：就绪后只拉一次，免得日志每半分钟刷一行。"""
    f, t = feature({(4, 1): 4}, [True])
    for _ in range(5):
        asyncio.run(f.poll({'ui': {'desire_poll': True}}))
    assert sum(1 for op, _ in t.calls if op == 'desire_bag_stats') == 1


def test_poll_refreshes_again_after_the_session_drops(feature):
    f, t = feature({(4, 1): 4}, [True])
    settings = {'ui': {'desire_poll': True}}
    asyncio.run(f.poll(settings))
    f.state.installed = False
    asyncio.run(f.poll(settings))
    f.state.installed = True
    asyncio.run(f.poll(settings))
    assert sum(1 for op, _ in t.calls if op == 'desire_bag_stats') == 2, '新会话要重新拉一次'


def test_cross_quality_failure_pause_after_success(feature):
    f,t=feature({(4,1):80,(4,2):80,(4,3):80},[False]*22+[True,False],success_after_failures=20,max_attempts=50)
    pauses=[];f.panel.show_success_pause=pauses.append
    statuses=[];original=f.panel.set_status
    f.panel.set_status=lambda text:(statuses.append(text),original(text))
    asyncio.run(f.run_batch())
    assert len(t.composed())==23
    assert pauses==[22]
    assert '距上次成功连续失败 0 次' in f.panel.status
    assert any('连续失败 22 次' in text for text in statuses)
    assert any('连续失败 0/2' in text for text in statuses)
    logged=rows(mod.LOG_PATH)
    assert len(logged)==23 and logged[-1]['success']=='1'
    assert not any(op=='desire_compose_close' for op,_ in t.calls)


def test_failure_counter_resets_on_success(feature):
    f,t=feature({(4,1):30},[False,True,False,False,True,False],success_after_failures=3,max_attempts=6)
    pauses=[];f.panel.show_success_pause=pauses.append
    asyncio.run(f.run_batch())
    assert not pauses
    assert '距上次成功连续失败 1 次' in f.panel.status


def test_failure_pause_threshold_inclusive(feature):
    f,t=feature({(4,1):30},[False,False,True,False],success_after_failures=2)
    pauses=[];f.panel.show_success_pause=pauses.append
    asyncio.run(f.run_batch())
    assert pauses==[2] and len(t.composed())==3


def _steps(t):
    return [(p['type'], p['quality'], bool(p.get('direct'))) for op, p in t.calls if op == 'desire_compose_once']


def test_lowest_tier_uses_one_click_of_any_kind(feature, tmp_path):
    """最低阶用一键放入，不限种类；往上只用所选种类，别的种类的蓝色不能动。"""
    f, t = feature({(5, 1): 4, (5, 2): 6, (4, 2): 2}, [False, False, True])
    t.one_click = True
    asyncio.run(f.run_batch())
    assert _steps(t) == [(5, 1, True), (5, 1, True), (4, 2, False)]
    assert t.counts[(5, 2)] == 6
    assert [r['type'] for r in rows(tmp_path / 'desire_compose.csv')] == ['5', '5', '4']


def test_one_click_never_spends_other_kinds_above_the_start_tier(feature):
    """最低阶全用光后，一键放入会去拿蓝色，这时必须换回所选种类。"""
    f, t = feature({(5, 2): 6, (4, 2): 4}, [False, False])
    t.one_click = True
    asyncio.run(f.run_batch())
    assert _steps(t) == [(4, 2, False), (4, 2, False)]


def test_one_click_is_not_used_when_start_tier_is_orange(feature):
    f, t = feature({(5, 4): 6, (4, 4): 2}, [False], start_quality=4, max_material_quality=4)
    t.one_click = True
    asyncio.run(f.run_batch())
    assert _steps(t) == [(4, 4, False)]


def test_batch_ends_when_only_other_kinds_are_left(feature):
    """所选种类一对都没有了就收尾，不会拿别的种类空合到上限。"""
    f, t = feature({(5, 1): 20, (4, 2): 2}, [False, False, True])
    t.one_click = True
    asyncio.run(f.run_batch())
    assert _steps(t) == [(5, 1, True), (5, 1, True), (4, 2, False)]
    assert t.counts[(5, 1)] == 16


def test_stuck_reward_window_stops_cleanly_and_keeps_the_record(feature, tmp_path):
    f, t = feature({(4, 1): 10}, [True] * 5)
    original = t.call

    async def call(op, payload=None):
        value = await original(op, payload)
        return {**value, 'rewardOpen': True} if op == 'desire_compose_once' else value

    t.call = call
    asyncio.run(f.run_batch())
    assert len(t.composed()) == 1 and len(rows(tmp_path / 'desire_compose.csv')) == 1
    assert '手动关闭' in f.panel.status


def test_locked_session_tells_the_user_how_to_recover(feature):
    f, t = feature({(4, 1): 4}, [])

    async def call(op, payload=None):
        raise ExecutionUncertain('前次操作结果未知，需核对恢复记录')

    t.call = call
    asyncio.run(f.handle('native_preview', {}))
    assert '重开一次游戏' in f.panel.message


def test_panel_inputs_stay_readable_in_a_short_window(tmp_path, monkeypatch):
    """窗口矮时滚动而不是压扁输入框；Mac 不会自动拉宽输入框，宽度要自己留够。"""
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from package.plugin_manager.panels import DesirePanel
    from package.plugin_manager.store import PluginConfigStore
    from package.ui.styles import APP_STYLESHEET
    app = QApplication.instance() or QApplication([])
    panel = DesirePanel(PluginConfigStore(tmp_path / 'plugins.json'))
    panel.setStyleSheet(APP_STYLESHEET)
    panel.resize(900, 360)
    panel.show()
    app.processEvents()
    boxes = [panel.start_quality, panel.max_quality, panel.max_attempts, *panel.limits.values()]
    for box in boxes:
        assert box.height() >= box.minimumSizeHint().height(), box.objectName()
        editor = box.lineEdit()
        assert editor.width() >= editor.fontMetrics().horizontalAdvance(box.text()) + 4, box.objectName()
    panel.set_ready(True)
    assert panel.status.text() == '已就绪，可以开始合成'
    panel.set_status('本批结束')
    panel.set_ready(False)
    assert panel.status.text() == '本批结束', '批次结果不能被就绪提示盖掉'
    panel.set_quality_names({6: '真名'})
    assert panel.limit_labels[6].text() == '6 真名'
    panel.close()
