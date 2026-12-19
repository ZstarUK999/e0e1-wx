import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyleOptionViewItem

from package.plugin_manager.season_activity import SeasonActivityPanel, _activity_minutes, activity_row
from package.plugin_manager.season_insight import SeasonInsightFeature, SeasonInsightPanel
from package.plugin_manager.store import PluginConfigStore
from package.ui.styles import build_data_qss, build_form_qss
from tools.test_season_insight import app


def column(table, title):
    return next(index for index in range(table.columnCount())
                if table.horizontalHeaderItem(index).text() == title)


def battle(number, energy, opponent=100004, winner=100001):
    return dict(battleId=number, time=1792840000000 + number * 60000, winRoleId=winner,
                roleInfo=dict(roleId=100001, energy=energy), tarRoleInfo=dict(roleId=opponent))


def test_activity_uses_guard_battles_for_time_and_exact_pill_formula():
    settlement = dict(id='100001', dieNum=4)
    edges = [battle(40, 50, opponent=1), battle(1, 80, opponent=1)]
    row = activity_row(settlement, _activity_minutes(edges), 1)
    assert row['activeMinutes'] == 39
    assert row['activeReviveCount'] == 1
    assert row['pillCount'] == -1
    assert activity_row(settlement, None, None)['activeMinutes'] is None
    assert _activity_minutes([battle(1, 100)]) == 0


def test_own_legion_history_aggregation_drilldown_and_saved_ratings(app, tmp_path):
    async def run():
        store = PluginConfigStore(tmp_path / 'plugins.json')
        insight = SeasonInsightPanel(store)
        panel = SeasonActivityPanel(insight)
        score_column = column(panel.summary, '积分')
        pills_column = column(panel.summary, '爆丹次数')
        time_column = column(panel.summary, '活跃时长（分钟）')
        power_column = column(panel.summary, '当前战力')
        account = '100001:42'
        wars = [dict(warId=war, name=name, bTimeId=index, seasonId=2, legionId=legion)
                for index, (war, name, legion) in enumerate(
                    [('old', '初赛', 42), ('new', '决赛', 42), ('other', '其他阴司', 43)], 1)]
        calls = []
        member_ids = ['100001', '100002']
        first_combo = None

        async def fetch(op, args):
            nonlocal first_combo
            if op == 'open_view':
                assert args=={'view':'activity'}
                return {'opened':True}
            calls.append((op, args))
            if op == 'history':
                return dict(account=account, legionId=42, rows=wars)
            if op == 'legion_roster':
                assert args == {'own': True}
                return dict(account=account, legionId=42, memberIds=member_ids,
                            memberPowers={'100001': 100000000, '100002': 99990000})
            if op == 'statistics':
                assert args['warId'] in ('old', 'new')
                rows = [dict(id='100001', name='甲', score=80 if args['warId'] == 'old' else 120,
                             dieNum=7, killRoleNum=3, killGuardNum=2)]
                if args['warId'] == 'new':
                    rows.append(dict(id='100002', name='乙', score=220))
                    rows.append(dict(id='100003', name='已离开', score=999))
                return dict(account=account, warId=args['warId'], rows=rows)
            assert op == 'reports' and args['roleId'] in (100001, 100002, 100003)
            if first_combo is None:
                assert [op for op, _ in calls] == ['history', 'legion_roster', 'statistics', 'statistics', 'reports']
                assert panel.summary.item(1, score_column).text() == '100'
                assert panel.summary.item(1, time_column).text() == '—'
                first_combo = panel.summary.cellWidget(1, 0)
                saved = json.loads(insight.cache_path.read_text(encoding='utf-8'))['微信:' + account]
                assert saved['activity_members'] == member_ids
                assert set(saved['activity_wars']) == {'old', 'new'}
                assert saved['activity_wars']['old']['rows'][0]['score'] == 80
            reports = []
            if args['roleId'] == 100001:
                pvp = {number: battle(number, 100 if number == 21 else 60) for number in range(32, 15, -1)}
                if args.get('reportFilter') == 'players':
                    reports = list(pvp.values())
                elif args.get('reportFilter') == 'guards':
                    reports = [battle(number, 60, opponent=1) for number in range(47, 0, -1) if number not in pvp]
                else:
                    reports = [pvp.get(number) or battle(number, 60, opponent=1) for number in range(47, 0, -1)]
            start = args['start']
            return dict(rows=reports[start:start + args['pageSize']], total=len(reports))

        feature = SeasonInsightFeature(SimpleNamespace(season_insight=fetch, platform_name='微信'),
                                       SimpleNamespace(installed='one', closing=False), insight, None, activity=panel)
        panel.set_ready(True)
        panel.refresh.click()
        await feature.job
        all_pages = [(args['warId'], args['roleId'], args['start']) for op, args in calls
                     if op == 'reports' and args.get('reportFilter', 'all') == 'all']
        assert sorted(all_pages) == [('new', 100001, 0), ('new', 100001, 45), ('new', 100002, 0),
                                     ('old', 100001, 0), ('old', 100001, 45)]
        pvp_pages = [(args['warId'], args['roleId'], args['start']) for op, args in calls
                     if op == 'reports' and args.get('reportFilter') == 'players']
        assert sorted(pvp_pages) == [('new', 100001, 0), ('old', 100001, 0)]
        saved_reports = insight.cache['微信:' + account]['reports']
        assert set(saved_reports) == {'new:100001:players', 'old:100001:players',
                                      'new:100001:guards', 'new:100002:guards', 'old:100001:guards'}
        assert len(saved_reports['new:100001:guards']['rows']) == 30
        assert panel.summary.rowCount() == 2
        assert panel.summary.cellWidget(1, 0) is first_combo
        assert panel.summary.item(0, 1).text() == '乙'
        assert panel.summary.item(1, score_column).data(Qt.ItemDataRole.DisplayRole) == 100
        assert panel.summary.item(1, pills_column).data(Qt.ItemDataRole.DisplayRole) == 2
        assert panel.summary.item(1, time_column).data(Qt.ItemDataRole.DisplayRole) == 46
        option = QStyleOptionViewItem()
        panel.summary.itemDelegate().initStyleOption(option, panel.summary.model().index(1, power_column))
        assert option.text == '1亿'
        panel.summary.sortItems(power_column, Qt.SortOrder.DescendingOrder)
        assert panel.summary.item(0, 1).text() == '甲'
        panel.summary.sortItems(score_column, Qt.SortOrder.DescendingOrder)
        panel.summary.cellClicked.emit(1, 1)
        assert [panel.details.item(row, 1).text() for row in range(2)] == ['决赛', '初赛']
        assert panel.details.item(0, 3).text() == '120'
        assert panel.details.item(0, column(panel.details, '守卫击杀')).text() == '30'
        assert panel.details.item(0, column(panel.details, '本场阴司')).text() == '阴司 #42'
        assert insight.cache['微信:' + account]['battle_affiliations']['new']['100003']['legionId'] == '42'
        next(button for button in panel.modes.buttons() if button.text() == '最高').click()
        assert panel.summary.item(1, score_column).text() == '120'
        next(button for button in panel.modes.buttons() if button.text() == '最低').click()
        assert panel.summary.item(1, score_column).text() == '80'

        panel.summary.cellWidget(1, 0).setCurrentText('合格')
        panel.summary.cellWidget(0, 0).setCurrentText('不合格')
        assert {panel.summary.item(1, col).background().color().name()
                for col in range(panel.summary.columnCount())} == {'#e2f3e4'}
        assert {panel.summary.item(0, col).background().color().name()
                for col in range(panel.summary.columnCount())} == {'#fbe2e1'}
        panel.setStyleSheet(build_form_qss() + build_data_qss())
        panel.resize(1100, 650)
        panel.show()
        panel.summary.selectRow(0)
        app.processEvents()
        combo = panel.summary.cellWidget(0, 0)
        assert combo.height() >= combo.fontMetrics().height() + 6
        assert combo.width() >= combo.fontMetrics().horizontalAdvance('不合格') + 40
        viewport = panel.summary.viewport().grab()
        rect = panel.summary.visualItemRect(panel.summary.item(0, score_column))
        ratio = viewport.devicePixelRatio()
        assert viewport.toImage().pixelColor(int((rect.right() - 5) * ratio),
                                             int(rect.center().y() * ratio)).name() == '#fbe2e1'
        panel.summary.sortItems(score_column, Qt.SortOrder.AscendingOrder)
        assert panel.summary.item(0, 1).text() == '甲'
        assert panel.summary.cellWidget(0, 0).currentText() == '合格'
        panel.summary.cellWidget(0, 0).setCurrentText('待定')
        assert panel.summary.item(0, time_column).background().style() == Qt.BrushStyle.NoBrush

        calls.clear()
        panel.refresh.click()
        await feature.job
        assert not any(op == 'reports' for op, _ in calls)

        restored = SeasonActivityPanel(SeasonInsightPanel(store))
        assert restored.summary.cellWidget(0, 0).currentText() == '不合格'
        assert restored.summary.cellWidget(1, 0).currentText() == '待定'
        assert restored.summary.item(1, time_column).text() == '46'
        assert restored.summary.item(1, power_column).data(Qt.ItemDataRole.DisplayRole) == 100000000
        restored.close()

        member_ids.remove('100001')
        calls.clear()
        panel.refresh.click()
        await feature.job
        assert panel.summary.rowCount() == 1 and panel.summary.item(0, 1).text() == '乙'
        assert not any(op == 'reports' for op, _ in calls)
        restored = SeasonActivityPanel(SeasonInsightPanel(store))
        assert restored.summary.rowCount() == 1 and restored.summary.item(0, 1).text() == '乙'
        restored.close()

        def export_players(filename):
            path = tmp_path / filename
            with patch('package.plugin_manager.season_activity.QFileDialog.getSaveFileName',
                       return_value=(str(path), '')):
                panel.export_web.click()
            html = path.read_text(encoding='utf-8')
            data = html.split('id="activity-data">', 1)[1].split('</script>', 1)[0]
            return json.loads(data)

        data = export_players('current.html')
        assert set(data['players']) == {'100002'}
        assert data['includeFormerMembers'] is False

        panel.include_former.click()
        assert panel.summary.rowCount() == 3
        former_row = next(row for row in range(3) if panel.summary.item(row, 1).text() == '已离开')
        panel.summary.cellClicked.emit(former_row, 1)
        assert panel.details.rowCount() == 1
        assert panel.details.item(0, column(panel.details, '积分')).text() == '999'
        data = export_players('all.html')
        assert set(data['players']) == {'100001', '100002', '100003'}
        assert data['includeFormerMembers'] is True

        calls.clear()
        panel.refresh.click()
        await feature.job
        assert ('new', 100003) in {(args['warId'], args['roleId']) for op, args in calls if op == 'reports'}
        restored = SeasonActivityPanel(SeasonInsightPanel(PluginConfigStore(store.path)))
        assert restored.include_former.isChecked()
        assert restored.summary.rowCount() == 3
        panel.include_former.click()
        assert panel.summary.rowCount() == 1
        await feature.close()
        restored.close()
        panel.close()
        insight.close()

    asyncio.run(run())


def test_average_drops_lowest_values_per_metric_and_persists_setting(app, tmp_path):
    path = tmp_path / 'plugins.json'
    panel = SeasonActivityPanel(SeasonInsightPanel(PluginConfigStore(path)))
    wars = {str(score): dict(warId=str(score), rows=[dict(id='100001', name='甲', score=score,
                killGuardNum=guards, killRoleNum=kills)])
            for score, guards, kills in [(10, 90, None), (20, 10, 6), (30, 80, 2), (40, 30, 4), (50, 20, None)]}
    panel.show_bucket(dict(activity_members=['100001'], activity_wars=wars))
    summary = panel.summary
    score_column = column(summary, '积分')
    guard_column = column(summary, '刨地次数')
    kills_column = column(summary, '杀人次数')
    assert summary.item(0, score_column).text() == '30'
    panel.average_drop_input.setValue(3)
    assert summary.item(0, score_column).text() == '45'
    assert summary.item(0, guard_column).text() == '85'
    assert summary.item(0, kills_column).text() == '—'
    assert '2 场纳入平均' in summary.item(0, score_column).toolTip()
    panel.summary.cellClicked.emit(0, 1)
    assert panel.details.rowCount() == 5
    for mode, expected in [('最高', '50'), ('最低', '10'), ('平均', '45')]:
        next(button for button in panel.modes.buttons() if button.text() == mode).click()
        assert summary.item(0, score_column).text() == expected
        assert panel.average_drop_input.isEnabled() == (mode == '平均')
    restored = SeasonActivityPanel(SeasonInsightPanel(PluginConfigStore(path)))
    assert restored.average_drop_input.value() == 3
    restored.close()
    panel.close()


def test_passive_reports_skip_unopened_and_keep_real_failures(app, tmp_path, caplog):
    async def run():
        insight = SeasonInsightPanel(PluginConfigStore(tmp_path / 'plugins.json'))
        panel = SeasonActivityPanel(insight)
        account = '100001:42'
        calls = []
        async def fetch(op, args):
            if op == 'history':
                assert args['includeReportKeys']
                return dict(account=account, legionId=42, rows=[dict(warId='w',name='段位赛',bTimeId=1)],
                            reportKeys=['w:100001:players','w:100001:guards'])
            if op == 'legion_roster':
                return dict(account=account, legionId=42, memberIds=['100001','100002'])
            if op == 'statistics':
                return dict(account=account, warId='w', rows=[dict(id=str(i), score=80) for i in (100001,100002)])
            if op == 'reports':
                calls.append((args['roleId'],args['reportFilter']))
                if args['reportFilter']=='players':
                    raise RuntimeError('Uncaught (in promise) Error: 游戏里还没打开过该玩家的玩家对战战报，请先在游戏里查看')
                raise RuntimeError('战报数据损坏')
            return {}
        feature = SeasonInsightFeature(SimpleNamespace(season_insight=fetch, platform_name='微信'),
                                       SimpleNamespace(installed='one', closing=False), insight, None, activity=panel)
        panel.set_ready(True)
        panel.refresh.click()
        await feature.job
        assert calls == [(100001,'players'),(100001,'guards')]
        assert '2 人次的战报尚未收齐' in panel.message.text()
        assert '1 项读取失败' in panel.message.text()
        assert '战报数据损坏' in caplog.text and '还没打开过' not in caplog.text
    asyncio.run(run())


def test_activity_missing_passive_settlement_is_not_a_failure(app, tmp_path, caplog):
    async def run():
        insight = SeasonInsightPanel(PluginConfigStore(tmp_path / 'plugins.json'))
        panel = SeasonActivityPanel(insight)
        account = '100001:42'
        wars = [dict(warId=w, name='段位赛', bTimeId=i, seasonId=2, legionId=42)
                for i, w in enumerate(('cached', 'missing', 'broken'), 1)]
        insight.cache['微信:' + account] = dict(wars={}, ranks={}, reports={},
            activity_wars={'cached': dict(name='段位赛', rows=[dict(id='100001', score=80)])})

        async def fetch(op, args):
            if op == 'history':
                return dict(account=account, legionId=42, rows=wars)
            if op == 'legion_roster':
                return dict(account=account, legionId=42, memberIds=[])
            if op == 'statistics':
                if args['warId'] == 'broken':
                    raise RuntimeError('血月战绩返回结构异常')
                raise RuntimeError('Uncaught (in promise) Error: 游戏里还没打开过该场血月的本阴司战绩，请先在游戏里打开后再读取（插件不再主动请求）')
            return dict(rows=[], total=0)

        feature = SeasonInsightFeature(SimpleNamespace(season_insight=fetch, platform_name='微信'),
                                       SimpleNamespace(installed='one', closing=False), insight, None, activity=panel)
        panel.set_ready(True)
        panel.refresh.click()
        await feature.job
        assert '2 场未收到最新结算' in panel.message.text()
        assert 'cached）：沿用缓存' in panel.message.toolTip()
        assert 'missing）：暂未收录' in panel.message.toolTip()
        assert '血月战绩返回结构异常' in caplog.text
        assert '游戏里还没打开过' not in caplog.text
        results = insight.cache['微信:' + account]['activity_wars']
        assert set(results) == {'cached'} and results['cached']['rows'][0]['score'] == 80
    asyncio.run(run())
