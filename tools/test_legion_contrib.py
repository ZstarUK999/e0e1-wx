"""阴司透视每日贡献：按天记账、跨天结算、漏记与缓存陈旧、日常节点接入。不连接游戏。"""
import asyncio
import csv
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from package.daily_tasks import routine as R
from package.plugin_manager import legion_contrib as C
from package.plugin_manager.automation import AutomationScheduler
from package.plugin_manager.legion import COLUMNS, LegionPanel
from tools.test_routine_nodes import FakeGame, context


def own(day, *rows, **extra):
    members = [dict(id=pid, name=name, contrib=total, contribDay=today, isOnline=True) for pid, name, total, today in rows]
    return dict(id='42', name='测试', own=True, serverDay=day, members=members, **extra)


def ms(text):
    return int(datetime.fromisoformat(text + '+08:00').timestamp() * 1000)


@pytest.fixture
def store(tmp_path):
    return C.ContribStore(tmp_path / 'legion_contrib.json')


def test_two_days_settle_the_first_day_whenever_it_was_read(store):
    store.record(own('2026-12-28', ('1', '甲', 1000, 100)))
    assert store.daily('42', '1', '2026-12-28')[:2] == (100, False)
    # 28 日读完后又涨到 500；29 日已经做了 30 才读。
    store.record(own('2026-12-29', ('1', '甲', 1430, 30)))
    assert store.daily('42', '1', '2026-12-28')[:2] == (500, True)
    assert store.daily('42', '1', '2026-12-29')[:2] == (30, False)
    assert store.total('42', '1', '2026-12-23', '2026-12-29') == (530, '2026-12-28')
    assert C.ContribStore(store.path).legions == store.legions


def test_missed_days_are_not_attributed_to_one_day(store):
    store.record(own('2026-12-25', ('1', '甲', 1000, 100), ('2', '乙', 50, 0)))
    store.record(own('2026-12-28', ('1', '甲', 1700, 0), ('2', '乙', 50, 0)))
    value, final, note = store.daily('42', '1', '2026-12-25')
    assert (value, final) == (100, False) and '合计 800' in note
    value, final, note = store.daily('42', '1', '2026-12-26')
    assert (value, final) == (None, False) and '12-25 至 12-27 合计 800' in note
    # 总数没变，漏记的天也能确定是 0。
    assert store.daily('42', '2', '2026-12-26')[:2] == (0, True)
    assert store.total('42', '1', '2026-12-23', '2026-12-29')[0] == 800


def test_leftover_today_value_of_offline_member_is_ignored(store):
    store.record(own('2026-12-28', ('1', '甲', 1000, 100)))
    data = own('2026-12-29', ('1', '甲', 1200, 300))
    data['members'][0].update(isOnline=False, lastOnlineTime=ms('2026-12-28T23:59:00'))
    store.record(data)
    assert store.daily('42', '1', '2026-12-28')[:2] == (300, True)
    assert store.daily('42', '1', '2026-12-29')[0] == 0


def test_stale_cache_right_after_midnight_is_corrected_by_later_read(store):
    store.record(own('2026-12-28', ('1', '甲', 1000, 100)))
    store.record(own('2026-12-29', ('1', '甲', 1000, 100)))
    store.record(own('2026-12-29', ('1', '甲', 1020, 20)))
    assert store.daily('42', '1', '2026-12-28')[:2] == (100, True)
    store.record(own('2026-12-29', ('1', '甲', 1000, 100)))
    assert store.daily('42', '1', '2026-12-28')[:2] == (100, True)


def test_rejoin_bad_rows_retention_and_corrupt_file(store, tmp_path):
    store.record(own('2026-11-01', ('1', '甲', 1000, 100)))
    store.record(own('2026-12-28', ('1', '甲', 1000, 100), ('2', '乙', 5, 9), ('3', '丙', None, None)))
    assert list(store.days('42')) == ['2026-12-28'] and set(store.days('42')['2026-12-28']) == {'1'}
    store.record(own('2026-12-29', ('1', '甲', 10, 10)))
    assert store.daily('42', '1', '2026-12-28')[0] is None
    path = tmp_path / 'bad.json'
    path.write_text('{"42": 3}', encoding='utf-8')
    assert C.ContribStore(path).legions == {}
    assert (tmp_path / 'bad.json.bad').read_text(encoding='utf-8') == '{"42": 3}'


def test_panel_shows_yesterday_column_week_tab_and_csv(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    today = C.game_today()
    panel = LegionPanel(SimpleNamespace(path=tmp_path / 'plugins.json'))
    panel.accept(own(C.shift(today, -1), ('1', '甲', 1000, 100), ('2', '乙', 50, 0)))
    panel.accept(own(today, ('1', '甲', 1430, 30), ('2', '乙', 50, 0)))
    column = next(i for i, (key, _) in enumerate(COLUMNS) if key == 'contribYesterday')
    assert {panel.table.item(i, 0).text(): panel.table.item(i, column).text() for i in range(2)} == {'1': '500', '2': '0'}
    table = panel.contrib.table
    assert [table.item(0, j).text() for j in range(table.columnCount())] == ['甲', '1', '—', '—', '—', '—', '—', '500', '30', '530']
    target = tmp_path / 'week.csv'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(target), 'CSV'))
    panel.contrib.export.click()
    with target.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.reader(stream))
    assert rows[1][-3:] == ['500', '30', '530'] and len(rows) == 3
    # 重新显示旧快照、看别的阴司都不记账。
    before = panel.contrib.store.legions
    panel.accept(own('2026-01-01', ('1', '甲', 1, 1)), refreshed=False)
    panel.accept(dict(id='7', name='别家', members=[dict(id='1', contrib=9, contribDay=1)]))
    assert panel.contrib.store.legions == before and panel.contrib.table.rowCount() == 0
    panel.close()


def test_legion_node_records_once_per_day_and_failure_does_not_block(tmp_path):
    class Game(FakeGame):
        homes = 0
        async def home(self):
            self.homes += 1
    calls = []
    async def record():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('页面没打开')
        return 80
    replies = {"legion_sign": {"done": True}, "legion_free_shop": {"done": True}, "ghost_gate_run": {"skip": True},
               "legion_bargain_state": {"unavailable": True}, "cross_arena_members": {"stage": 4, "stage_at": {}}}
    async def run():
        game = Game(replies)
        task = R.RoutineTask(game, 'legion', tmp_path / 'p.json', contrib_recorder=record)
        first = await task.run(context('routine_legion'))
        assert first.status == 'waiting' and 'contrib' in first.message
        assert any(op == 'legion_sign' for op, _ in game.calls)
        assert (await task.run(context('routine_legion'))).status == 'success'
        await task.run(context('routine_legion'))
        assert len(calls) == 2 and game.homes == 4
    asyncio.run(run())


def test_automation_recorder_reads_own_legion_into_panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    panel = LegionPanel(SimpleNamespace(path=tmp_path / 'plugins.json'))
    replies = [own(C.game_today(), ('1', '甲', 10, 3)), None]
    async def legion_read(lid):
        assert lid == 'own'
        return replies.pop(0)
    scheduler = AutomationScheduler.__new__(AutomationScheduler)
    scheduler.view = SimpleNamespace(pages={'legion': panel})
    scheduler.state = SimpleNamespace(installed='s', closing=False)
    scheduler.transport = SimpleNamespace(legion_read=legion_read)
    record = scheduler._contrib_recorder()
    assert asyncio.run(record()) == 1 and panel.contrib.table.rowCount() == 1
    assert asyncio.run(record()) == 0
    scheduler.view = SimpleNamespace(pages={})
    assert scheduler._contrib_recorder() is None
    panel.close()
