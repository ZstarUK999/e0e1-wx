"""首领日常仅用假连接验证次数约束、旧配置和测试按钮。"""
import asyncio
import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from package.daily_tasks.boss_daily import BossDailyTask
from package.daily_tasks.scheduler import ExecutionUncertain
from package.plugin_manager.lazy_runtime import operation_features, factory_source
from package.plugin_manager.store import PluginConfigStore, default_config, validate_config
from package.plugin_manager.window import PluginWindow


def test_panel_and_upgrade(tmp_path, monkeypatch):
    config = default_config()
    config['daily']['tasks'].pop('boss_daily')
    assert not validate_config(config)['daily']['tasks']['boss_daily']['enabled']
    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / 'test.json')
    window = PluginWindow(store)
    panel = window.task_panels['boss_daily']
    assert '首领对战' in panel.test_button.text()
    panel.fields['params.ship'].setChecked(False)
    panel.save_button.click()
    assert store.snapshot()['daily']['tasks']['boss_daily']['params']['ship'] is False
    window.game_connected = window.runtime_ready = True
    window._update_test_actions()
    sent = []
    window.test_requested.connect(lambda *a: sent.append(a))
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    panel.fields['params.ship'].setChecked(True)
    panel.test_button.click()
    assert not sent and '保存' in window.action_label.text()
    panel.fields['params.ship'].setChecked(False)
    panel.test_button.click()
    assert sent == [('boss_daily', {'force_trigger': True})]
    window.finish_test('boss_daily', 'ok')
    window.close()
    app.processEvents()
    assert operation_features('routine_boss_start') == ['ui','routine','boss_daily']
    assert 'function planPveStep' in factory_source('boss_daily')


class Fake:
    role = 123
    time = 1800000000
    fail = False

    def __init__(self):
        self.transport = self
        self.started = []
        self.used = {}
        self.homes = 0

    async def routine_clock(self):
        return dict(role_id=self.role, server_now=self.time)

    async def home(self):
        self.homes += 1

    async def call(self, op, args):
        key = (self.role, self.time // 86400, args['kind'])
        limit = 3
        if op == 'routine_boss_prepare':
            used = self.used.get(key, 0)
            if used >= limit:
                return {'message': '今日挑战次数已用完'}
            return {'ready': True, 'attempt': used + 1, 'limit': limit}
        if op == 'routine_boss_start':
            self.started.append(args['kind'])
            if self.fail:
                raise TimeoutError('lost')
            self.used[key] = self.used.get(key, 0) + 1
            return {'state':'done','message':'已结算'}
        raise AssertionError(op)


def test_daily_once_after_restart(tmp_path):
    game = Fake()
    ctx = SimpleNamespace(stop_requested=lambda:False, task=SimpleNamespace(
        params={'ship':True,'dragon':True,'spider':True}))
    def run():
        return asyncio.run(BossDailyTask(game,tmp_path).run(ctx,force_trigger=False))
    game.fail = True
    with pytest.raises(ExecutionUncertain):
        run()
    game.fail = False
    for _ in range(10):
        result = run()
    assert result.status == 'skipped'
    # 第一次失败时游戏没记次数：按游戏的次数重打这一次，三个首领各打满 3 次，超出由游戏拦。
    assert game.started == ['ship']*4 + ['spider']*3 + ['dragon']*3
    assert result.message.count('今日挑战次数已用完') == 3
    game.role += 1
    run()
    game.role -= 1
    game.time += 86400
    run()
    assert game.started[-2:] == ['ship','ship']


def test_bosses_use_all_attempts(tmp_path):
    game = Fake()
    ctx = SimpleNamespace(stop_requested=lambda:False, task=SimpleNamespace(
        params={'ship':True,'dragon':False,'spider':True}))
    def run():
        return asyncio.run(BossDailyTask(game,tmp_path).run(ctx,force_trigger=False))
    results = [run() for _ in range(8)]
    assert game.started == ['ship']*3 + ['spider']*3
    assert [r.status for r in results[:6]] == ['success']*6
    assert results[-1].status == 'skipped' and '今日挑战次数已用完' in results[-1].message
    day = tmp_path / str(game.role)
    assert sorted(p.name for p in next(day.iterdir()).iterdir()) == [
        'ship-1.txt','ship-2.txt','ship-3.txt','spider-1.txt','spider-2.txt','spider-3.txt']



def test_manual_training_is_isolated(tmp_path):
    game = Fake()
    ctx = SimpleNamespace(stop_requested=lambda: False, task=SimpleNamespace(
        params={'ship': True, 'spider': True}))
    ops = []
    async def manual(op, args):
        ops.append(op)
        if op == 'routine_boss_loadout':
            assert args == {'expected': {'zijin': True}}
            return dict(problems=['傀儡装未穿戴紫金翎'])
        assert args['manual'] and args['kind'] == 'ship'
        return dict(state='done', message='本地演练')
    game.call = manual
    task = BossDailyTask(game, tmp_path / 'boss-daily')
    assert asyncio.run(task.run(ctx, force_trigger=True)).status == 'skipped'
    assert not ops
    task._save_snapshot(game.role, {'leftTeam': {'roleId': game.role}})
    for _ in range(2):
        result = asyncio.run(task.run(ctx, force_trigger=True))
    assert ops == ['routine_boss_loadout', 'routine_boss_train'] * 2
    assert '正式挑战会跳过' not in result.message and '自动换上' in result.message
    assert not task.directory.exists()
    files = list((tmp_path / "boss-logs").rglob("*.jsonl"))
    assert len(files) == 2
    for path in files:
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        assert [r["event"] for r in rows] == ["start", "routine_boss_train", "end"]
        assert all("snapshot" not in r for r in rows)


def test_loadout_passed_per_role(tmp_path):
    game = Fake()
    seen = []
    async def call(op, args):
        seen.append(args.get('loadout'))
        return {'message': '出战配置与设置不符，未进场：傀儡装未穿戴紫金翎'}
    game.call = call
    mine = {'eye': 410, 'links': [407, None, None], 'sanshi': 0, 'artifact': None,
            'temper': None, 'artifact_desire': None, 'zijin': True}
    ctx = SimpleNamespace(stop_requested=lambda: False, task=SimpleNamespace(
        params={'ship': True, 'spider': False, 'dragon': False, 'loadouts': {str(game.role): mine}}))
    result = asyncio.run(BossDailyTask(game, tmp_path).run(ctx))
    assert result.status == 'skipped' and '紫金翎' in result.message
    game.role += 1
    asyncio.run(BossDailyTask(game, tmp_path).run(ctx))
    assert seen == [mine, {'zijin': True}]
    assert not any(tmp_path.rglob('*.txt'))


class GearGame(Fake):
    """只有穿着紫金翎（1003）才能进场；换装按 expect 判断玩家是否自己换过。"""
    def __init__(self):
        super().__init__()
        self.worn = 1002
        self.log = []
        self.wear_error = None

    async def call(self, op, args):
        if op == 'routine_boss_wear':
            assert args['role'] == str(self.role) and args['day']
            if self.wear_error:
                raise self.wear_error
            if args.get('expect') not in (None, self.worn):
                return {'done': True, 'changed': True}
            self.worn = args['id']
            self.log.append(args['id'])
            return {'done': True, 'name': {1002: '恶鬼夜叉', 1003: '紫金翎'}[args['id']]}
        if op == 'routine_boss_prepare':
            ready = await super().call(op, args)
            if ready.get('ready') and self.worn != 1003:
                return {'wear': {'id': 1003, 'from': self.worn}}
            return ready
        assert self.worn == 1003
        self.log.append('fight')
        return await super().call(op, args)


def test_gear_swapped_and_restored(tmp_path):
    from package.daily_tasks.scheduler import RetryableTaskError
    game = GearGame()
    ctx = SimpleNamespace(stop_requested=lambda: False, task=SimpleNamespace(params={'spider': True}))
    path = tmp_path / str(game.role) / 'gear.json'
    def run():
        return asyncio.run(BossDailyTask(game, tmp_path).run(ctx))
    result = run()
    assert result.status == 'success' and result.next_delay_seconds == 2 and '已换回傀儡装恶鬼夜叉' in result.message
    assert game.log == [1003, 'fight', 1002] and not path.exists()
    # 对局结果未知：不碰界面，记录留着；下一轮照常打，打完换回最初那件。
    game.fail = True
    with pytest.raises(ExecutionUncertain):
        run()
    assert game.worn == 1003 and path.exists()
    game.fail = False
    run()
    assert game.worn == 1002 and not path.exists()
    # 换回暂时失败：成绩照常返回，次数打完后的下一轮仍会换回。
    game.worn = 1003
    path.write_text('{"id": 1003, "from": 1002}', encoding='utf8')
    game.wear_error = RetryableTaskError('界面被阻挡')
    result = run()
    assert result.status == 'success' and '下一轮再试' in result.message and path.exists()
    game.wear_error = None
    assert run().status == 'skipped' and game.worn == 1002 and not path.exists()
    # 玩家中途自己换过，保留玩家的选择。
    game.worn = 1005
    path.write_text('{"id": 1003, "from": 1002}', encoding='utf8')
    run()
    assert game.worn == 1005 and not path.exists()


def test_loadout_validation():
    from package.plugin_manager.store import validate_boss_params
    ok = {'ship': True, 'spider': True, 'dragon': False}
    validate_boss_params(ok)
    validate_boss_params({**ok, 'loadouts': {'123': {'eye': 410, 'links': [407, None], 'zijin': True}}})
    for bad in ({**ok, 'extra': 1}, {**ok, 'loadouts': {'abc': {}}}, {**ok, 'loadouts': {'1': {'eye': '410'}}},
                {**ok, 'loadouts': {'1': {'links': [1, 2, 3, 4]}}}, {**ok, 'loadouts': {'1': {'zijin': 1}}},
                {**ok, 'loadouts': {'1': {'pet': 1}}}):
        with pytest.raises(ValueError):
            validate_boss_params(bad)


def test_loadout_panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / 'test.json')
    window = PluginWindow(store)
    panel = window.task_panels['boss_daily']
    requested = []
    window.loadout_requested.connect(requested.append)
    panel.loadout_pull.click()
    assert requested == ['boss_daily']
    assert not panel.loadout_boxes['eye'].isEnabled()
    pets = [{'cfg': 407, 'name': '更鬼', 'stage': 3}, {'cfg': 410, 'name': '缝影娘', 'stage': 6}]
    state = {'role': '42', 'problems': [],
             'current': {'eye': pets[1], 'links': [pets[0]], 'sanshi': 1, 'artifact': 5, 'temper': 2,
                         'artifact_desire': None, 'fashion': [{'name': '紫金翎'}], 'zijin': True},
             'options': {'pets': pets, 'sanshi': [{'id': 0, 'name': '方案1'}, {'id': 1, 'name': '方案2'}],
                         'artifacts': [{'id': 5, 'name': '射日弓'}], 'tempers': [{'id': 2, 'name': '贪财'}],
                         'artifact_desires': []}}
    panel.set_loadout_state(state)
    assert panel.loadout_boxes['eye'].currentText() == '缝影娘（轮回6）'
    assert '尚未保存' in panel.loadout_status.text()
    panel.loadout_boxes['link1'].setCurrentIndex(panel.loadout_boxes['link1'].findData(410))
    panel.save_button.click()
    saved = store.snapshot()['daily']['tasks']['boss_daily']['params']['loadouts']['42']
    assert saved == {'eye': 410, 'links': [407, 410, None], 'sanshi': 1, 'artifact': 5, 'temper': 2,
                     'artifact_desire': None, 'zijin': True}
    # 再次读取时显示已保存的值，而不是当前装备。
    panel.set_loadout_state({**state, 'current': {**state['current'], 'sanshi': 0},
                             'problems': ['三尸应为方案2，当前方案1']})
    assert panel.loadout_boxes['sanshi'].currentData() == 1
    assert '不符' in panel.loadout_status.text()
    window.close()
    app.processEvents()


@pytest.mark.parametrize('task_id', ['arena','routine_legion','routine_fixed','sanshi_raid','artifact_raid'])
def test_local_challenge_flow(task_id):
    from package.daily_tasks.challenge_training import run_training
    from package.daily_tasks.config import parse_config
    from package.daily_tasks.scheduler import TaskContext
    task = parse_config(default_config()['daily']).tasks[task_id]
    ctx = TaskContext(task, None, lambda: False)
    result = asyncio.run(run_training(ctx, {}))
    assert "本地流程演练" in result.message and "没有符合" not in result.message


def test_stop_during_fight(tmp_path):
    game = Fake()
    ops = []

    async def call(op, args):
        ops.append(op)
        return dict(ready=True, attempt=1, limit=3, state="running")

    game.call = call
    ctx = SimpleNamespace(stop_requested=lambda: "routine_boss_start" in ops,
                          task=SimpleNamespace(params={"ship": True}))
    with pytest.raises(ExecutionUncertain, match="手动完成"):
        asyncio.run(BossDailyTask(game, tmp_path / "boss-daily").run(ctx))
    assert ops == ["routine_boss_prepare", "routine_boss_start", "routine_boss_stop"]
    path, = (tmp_path / "boss-logs").rglob("*.jsonl")
    assert json.loads(path.read_text(encoding="utf8").splitlines()[-1])["event"] == "interrupted"
    ctx.stop_requested = lambda: False
    assert (tmp_path / "boss-daily" / str(game.role)).exists()


def test_dragon_leaves_theater(tmp_path):
    """真龙准备好后停在酆都战场里：取消或点击前出错，都要让运行时退出战场。"""
    game = Fake()
    ops = []

    async def call(op, args):
        ops.append(op)
        if op == "routine_boss_start":
            raise RuntimeError("当前界面被阻挡")
        return dict(ready=True, attempt=1, limit=3)

    game.call = call
    ctx = SimpleNamespace(stop_requested=lambda: bool(ops), task=SimpleNamespace(params={"dragon": True}))
    task = BossDailyTask(game, tmp_path / "boss-daily")
    assert asyncio.run(task.run(ctx)).status == "skipped"
    assert ops == ["routine_boss_prepare", "routine_boss_stop"] and game.homes == 1
    ops.clear()
    ctx.stop_requested = lambda: False
    with pytest.raises(ExecutionUncertain, match="界面被阻挡"):
        asyncio.run(task.run(ctx))
    assert ops == ["routine_boss_prepare", "routine_boss_start", "routine_boss_stop"]


def test_shipping_exclusive():
    from package.daily_tasks.routine_items import item_runners
    from package.plugin_manager.automation import AutomationScheduler
    config = default_config()
    boss = config["daily"]["tasks"]["boss_daily"]
    view = SimpleNamespace(store=SimpleNamespace(snapshot=lambda: config))
    for enabled, ship in [(True, True), (False, True), (True, False)]:
        boss["enabled"] = enabled
        boss["params"]["ship"] = ship
        params = AutomationScheduler._arena_params(SimpleNamespace(view=view))
        items = item_runners(SimpleNamespace(node="legion", params=params), None)
        assert ("shipping" in dict(items)) == (not (enabled and ship))
