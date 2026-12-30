import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtCore import Qt
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from package.plugin_manager.duel_editor import SlotEditor, summarize, summarize_streak, tier
from package.plugin_manager.friend_simulation import FriendSimulationPanel, replay_check, replay_frame_lag

RULES = [800, 1.03, 100, 60]


def result(left, seconds):
    return dict(scores=[left, 1600-left], win=left>800, seconds=seconds)


class TestDuel(unittest.IsolatedAsyncioTestCase):
    def test_grade(self):
        s = summarize([result(1604, 13)], RULES)
        self.assertEqual(s['fastest'], 13)
        self.assertEqual(s['grade'], 200)
        self.assertIsNone(s['loss'])
        self.assertEqual(summarize([result(-4, 13)], RULES)['grade'], -200)
        self.assertEqual(summarize([result(1400, 60)], RULES)['grade'], 75)
        self.assertEqual(summarize([result(800, 60)], RULES)['ties'], 1)
        self.assertEqual(summarize([result(800, 60)], [100,1,100,60])['fastest'], 3)
        s = summarize([result(1604, 30), result(-4, 30)], RULES)
        self.assertEqual((s['rate'], s['grade'], s['margin']), (50, 0, 0))

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.panel = FriendSimulationPanel()
        book = dict(id=11, name='天书', level=8, max=8,
                    nodes=[dict(id=i, name=n, level=i, max=3, value=0) for i,n in
                           enumerate(['悟道','两仪·金灵','分支','三合·灭却','分支','觉醒·十绝'],9)])
        pet = dict(id=21, name='阵眼', skins=[], ranked=True, skills=[], own=None)
        data = dict(left=[book],right=[book],catalog=[book],pets=[pet],limits=[450,500],
                    slots=[dict(id=21,rank=0,level=200,skills={},skins={}),None,None,None],
                    complete=True)
        self.panel.data = data
        self.panel.record = dict(snapshot='{}')
        self.panel.inputs['left'].load(data,{})
        self.panel.switch_side()
        self.panel.controls(False)

    def test_editor(self):
        side = self.panel.inputs['left']
        self.assertEqual(len(tier(side.data['left'][0], '两仪')), 3)
        side.fill('三合')
        self.assertEqual(len(side.options()['books']['0']['nodes']), 5)
        editor = SlotEditor(side,'pets',0)
        self.assertFalse(editor.own.model().item(1).isEnabled())
        editor.fields['level'][0].setValue(300)
        editor.save()
        self.assertEqual(side.options()['pets']['0'], {'id':21,'level':300})
        self.panel.opponent.setCurrentIndex(1)
        right = self.panel.inputs['right']
        self.assertTrue(right.readonly)
        self.assertEqual(right.options(),{})

    def test_switch_pet_inherits_pending_and_saved_settings(self):
        side = self.panel.inputs['left']
        base = side.data['slots'][0]
        base.update(passives=[[101, 3], [102, 2]], skills={'11': 2, '12': 1}, skins={'1': 2})
        side.data['passives'] = [dict(id=i, name=str(i), quality=4, max=10,
                                      effects=[str(x) for x in range(1, 11)])
                                 for i in (101, 102, 103)]
        def skill(ident, stage=0):
            return dict(id=ident, stage=stage, name=str(ident), max=10)
        side.catalog['pets'][21].update(skills=[skill(11),skill(12,1)],
                                        skins=[dict(id=1,name='旧皮肤',max=5)])
        side.catalog['pets'][22] = dict(id=22, name='新鬼仆', ranked=True, own=None,
            skills=[skill(31),skill(32),skill(33,1)],
            skins=[dict(id=2,name='新皮肤',max=3),dict(id=3,name='额外皮肤',max=5)])
        editor = SlotEditor(side,'pets',0)
        editor.fields['level'][0].setValue(321)
        editor.fields['rank'][0].setValue(1)
        editor.fields['skills.11'][0].setValue(8)
        editor.fields['skills.12'][0].setValue(6)
        editor.fields['skins.1'][0].setValue(4)
        editor.passives[0][0].setCurrentIndex(editor.passives[0][0].findData(102))
        self.assertFalse(editor.ok.isEnabled())
        editor.passives[0][0].setCurrentIndex(editor.passives[0][0].findData(103))
        editor.passives[0][1].setValue(7)
        editor.choice.setCurrentIndex(editor.choice.findData(22))
        self.assertEqual(editor.fields['skills.33'][0].value(), 6)
        self.assertEqual(editor.fields['skills.32'][0].value(), 1)
        self.assertEqual(editor.fields['skins.2'][0].value(), 3)
        self.assertEqual(editor.fields['skins.3'][0].value(), 5)
        editor.save()
        patch = side.options()['pets']['0']
        self.assertEqual(patch['passives'], {'0':[103,7]})
        self.assertEqual(patch['level'],321)
        self.assertEqual(patch['rank'],1)
        self.assertEqual(patch['skills'],{'31':8,'33':6})
        editor = SlotEditor(side,'pets',0)
        editor.choice.setCurrentIndex(editor.choice.findData(21))
        self.assertEqual(editor.fields['level'][0].value(),321)
        self.assertEqual(editor.fields['skills.12'][0].value(),6)
        self.assertEqual(editor.passives[0][0].currentData(),103)
        editor.reset_passives()
        editor.save()
        self.assertNotIn('passives',side.options()['pets']['0'])
        self.assertEqual(base['passives'],[[101,3],[102,2]])

    def test_capture_check(self):
        rows = [[1,800,800,0,0,31,30],[2,820,780,100,50,63,62]]
        self.assertEqual(replay_frame_lag(rows), 1)
        self.assertEqual(replay_frame_lag([rows[0][:5]]), 0)
        self.assertEqual(replay_frame_lag(rows + [[3,830,770,150,60,95,95]]), 0)
        record = dict(rows=rows,win=True)
        self.assertIn('一致', replay_check(record,record))
        mismatch = dict(rows=[rows[0],[2,820,780,99,50]],win=True)
        self.assertIn('第 2 秒', replay_check(record,mismatch))
        self.assertIn('次数不同',replay_check(record,dict(rows=rows[:1],win=True)))

    async def test_original_replay_ignores_edits(self):
        p = self.panel
        p.state = SimpleNamespace(installed='session', closing=False)
        p.inputs['left'].fill('三合')
        p.count.setValue(500)
        p.record.update(rows=[[1,800,800,0,0,31,28]],win=False)
        async def rpc(op,**kw):
            if op=='simulate':
                self.assertEqual(kw['count'],1)
                self.assertTrue(kw['fast'] and kw['replaySeed'])
                self.assertFalse(kw['mirror'] or kw['left'] or kw['right'])
                self.assertNotIn('seed',kw)
                self.assertEqual(kw['frameLag'],3)
                self.assertEqual(kw['mode'],'goodFriend')
                return {}
            return dict(done=True, message='完成', rules=RULES,
                        rounds=[dict(win=False, scores=[800,800], seconds=1, rows=p.record['rows'])])
        await p.simulate_plans(rpc,'1','session',False,True)
        self.assertIn('一致',p.message.text())

    def test_passive_profile_cache(self):
        from package.plugin_manager.friend_simulation import sync_pet_profiles
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            profiles = {'2':dict(target='2',at=121,formationLevel=19)}
            sync_pet_profiles(root,profiles)
            self.assertEqual(sync_pet_profiles(root,{}),profiles)
            self.assertEqual(sync_pet_profiles(root,{'2':dict(target='2',at=100)}),profiles)
            self.assertEqual(sync_pet_profiles(root,{'3':dict(target='2',at=130)}),profiles)
        side = self.panel.inputs['right']
        data = dict(self.panel.data,guest=True,weights=[10000,8000,6800,4600])
        data['slots'] = [data['slots'][0],dict(data['slots'][0],link=0),None,None]
        side.load(data,{})
        editor = SlotEditor(side,'pets',1)
        self.assertTrue(editor.fields['level'][0].isEnabled())
        editor.reject()

    async def test_friend_settings_and_pair(self):
        panel = self.panel
        panel.role = '1'
        panel.friends.addItem('甲', '2')
        panel.friend_names = {'2':'甲', '3':'乙'}
        panel.inputs['left'].energy.setValue(80)
        panel.opponent.setCurrentIndex(1)
        right = panel.inputs['right']
        self.assertIn('甲', panel.opponent_group.title())
        right.energy.setValue(75)
        right.lists['books'].item(0).setCheckState(Qt.Checked)
        self.assertEqual(right.options(), {'energy':75,'banned':[11]})
        right.clear_bans.click()
        self.assertEqual(right.options(), {'energy':75})
        calls=[]
        async def rpc(op, **kw):
            if op=='inspectFriend':
                return dict(panel.data,guest=True,complete=False,eyeGrowth=[[2,5],[5,10]])
            if op=='simulate':
                calls.append(kw)
                return {}
            return dict(done=True,message='完成',rounds=[result(1200,60)],rules=RULES)
        with TemporaryDirectory() as folder:
            panel.snapshot_dir = Path(folder)
            root = panel.snapshot_dir / panel.role
            root.mkdir()
            for uid in panel.friend_names:
                (root / (uid+'.json')).write_text(json.dumps(dict(snapshot=uid,saved='today')))
            panel.refresh_pair_choices(sorted(root.glob('*.json')))
            panel.state = SimpleNamespace(installed='session', closing=False)
            panel.transport = SimpleNamespace(friend_simulation=rpc)
            panel.opponent.setCurrentIndex(2)
            await panel.task
            self.assertTrue(panel.simulate.isEnabled(), panel.message.text())
            self.assertFalse(panel.replay.isEnabled())
            self.assertFalse(right.readonly)
            editor = SlotEditor(right,'pets',0)
            editor.fields['level'][0].setValue(210)
            self.assertIn('基础攻击 +50',editor.growth_preview.text())
            self.assertIn('基础生命 +100',editor.growth_preview.text())
            editor.reject()
            right.energy.setValue(60)
            await panel.simulate_plans(rpc, '2', 'session', False)
            self.assertEqual((calls[0]['leftSnapshot'],calls[0]['snapshot']),('2','3'))
            self.assertEqual(calls[0]['right'], {'energy':60})
            panel.output.setCurrentWidget(panel.history)
            self.assertIn('甲',panel.history.item(0).text())
            self.assertIn('乙',panel.history.item(0).text())
            for picker in panel.pickers.values():
                picker.blockSignals(True)
            panel.pickers['left'].setCurrentIndex(1)
            panel.refresh_history()
            self.assertIsNone(panel.history.item(0).data(Qt.UserRole))
            panel.pickers['right'].setCurrentIndex(0)
            panel.refresh_history()
            self.assertIn('胜率',panel.history.item(0).text())
            with panel.history_db() as db:
                stored=json.loads(db.execute('SELECT detail FROM duels').fetchone()[0])
                self.assertEqual(stored['sides'][1]['plan'],{'energy':60})
                self.assertEqual(stored['rounds'][0]['scores'],[1200,400])
            db.close()
            panel.opponent.setCurrentIndex(1)
            self.assertEqual(panel.inputs['left'].energy.value(),80)
            self.assertTrue(right.readonly)

    async def test_single_friend_both_pet_editors(self):
        panel = self.panel
        panel.role = '1'
        panel.record = None
        async def rpc(op, **kw):
            self.assertEqual(op,'inspectFriend')
            return dict(panel.data,guest=True,complete=False)
        with TemporaryDirectory() as folder:
            panel.snapshot_dir = Path(folder)
            path = panel.snapshot_dir / '1' / '2.json'
            path.parent.mkdir()
            path.write_text(json.dumps(dict(snapshot='2',saved='today')))
            panel.refresh_pair_choices([path])
            panel.controls(False)
            self.assertTrue(panel.opponent.isEnabled())
            panel.state = SimpleNamespace(installed='session', closing=False)
            panel.transport = SimpleNamespace(friend_simulation=rpc)
            panel.opponent.setCurrentIndex(2)
            await panel.task
            self.assertTrue(panel.simulate.isEnabled(),panel.message.text())
            for key, level in [('left',210),('right',230)]:
                side = panel.inputs[key]
                self.assertTrue(side.tabs.isEnabled() and side.tabs.isTabVisible(1))
                side.tabs.setCurrentIndex(1)
                editor = SlotEditor(side,'pets',0)
                editor.fields['level'][0].setValue(level)
                editor.save()
            self.assertEqual([s.options()['pets']['0']['level'] for s in panel.inputs.values()],[210,230])

    async def test_comparison(self):
        panel = self.panel
        panel.plans = {'A': {'energy':70}}
        panel.state = SimpleNamespace(installed='session', closing=False)
        calls=[]
        async def rpc(op, **kw):
            if op=='simulate':
                calls.append(kw)
                return {}
            return dict(done=True, message='完成', rounds=[result(1200,60)], rules=RULES)
        panel.opponent.setCurrentIndex(1)
        await panel.simulate_plans(rpc, '1', 'session', True)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0]['seed'],calls[1]['seed'])
        self.assertTrue(all(not x['mirror'] and x['right']=={} for x in calls))
        self.assertEqual(panel.results.count(),2)

    async def test_streak(self):
        panel = self.panel
        panel.role = '1'
        panel.friends.addItem('甲', '2')
        panel.state = SimpleNamespace(installed='session', closing=False)
        panel.mode.setCurrentIndex(panel.mode.findData('arena'))
        self.assertTrue(panel.streak.isHidden())
        panel.streak.setChecked(True)
        self.assertFalse(panel.streak_active())
        panel.mode.setCurrentIndex(panel.mode.findData('season'))
        self.assertFalse(panel.streak.isHidden() or panel.streak_costs.isHidden())
        self.assertEqual(panel.count.suffix(), ' 轮')
        panel.costs[1].setValue(6)
        panel.count.setValue(2)
        def fight(index, win, energy, start):
            return dict(result(1200 if win else 400, 20), set=index, energy=energy, start=start,
                        max=[10*e for e in energy], hp=[1,1])
        rounds = [fight(0, True, [100,100], [1000,1000]), fight(0, True, [95,100], [475,1000]),
                  fight(0, False, [90,100], [90,1000]),
                  fight(1, False, [100,100], [1000,1000]), fight(1, True, [100,94], [1000,470])]
        calls = []
        async def rpc(op, **kw):
            if op == 'simulate':
                calls.append(kw)
                return {}
            return dict(done=True, message='完成', rules=RULES, rounds=rounds if kw['id']==calls[-1]['id'] and calls[-1].get('streak')
                        else rounds[:2])
        with TemporaryDirectory() as folder:
            panel.snapshot_dir = Path(folder)
            panel.opponent.setCurrentIndex(1)
            await panel.simulate_plans(rpc, '2', 'session', False)
            self.assertEqual(calls[0]['streak'], {'cost':[5,6]})
            self.assertIn('A 先胜 1 轮，平均连胜 2.0 场', panel.message.text())
            stats = summarize_streak(rounds)
            self.assertEqual((stats['sets'],stats['fights'],stats['unfinished']), (2,5,0))
            self.assertEqual([[b['count'] for b in s['bouts']] for s in stats['sides']], [[2,1,1],[2,1]])
            self.assertEqual(stats['sides'][0]['bouts'][1]['hp'], 50)
            self.assertEqual(panel.streak_table.rowCount(), 5)
            self.assertEqual(panel.streak_table.item(1,6).text(), '50%')
            panel.output.setCurrentWidget(panel.history)
            self.assertIn('连战 2轮', panel.history.item(0).text())
            # Switched off, requests are exactly what they were before.
            panel.streak.setChecked(False)
            await panel.simulate_plans(rpc, '2', 'session', False)
            self.assertNotIn('streak', calls[1])
        self.assertEqual(summarize_streak(rounds[:2])['unfinished'], 1)


class TestFriendListAndProfiles(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.panel = FriendSimulationPanel()
        self.panel.state = SimpleNamespace(installed='session', closing=False)

    async def test_entering_page_opens_game_friend_list_once(self):
        panel = self.panel
        calls = []
        async def rpc(op, **kw):
            calls.append((op, kw.get('open')))
            if op == 'friends':
                return dict(role='1', version='v', opened=bool(kw.get('open')), profiles={}, rows=[])
            raise AssertionError(op)
        with TemporaryDirectory() as folder:
            panel.transport = SimpleNamespace(friend_simulation=rpc)
            panel.snapshots = Path(folder)
            panel.sync_friends(open_list=True)
            await panel.task
            self.assertEqual(calls[0], ('friends', True))
            # Passive refreshes from runtime must not reopen the list.
            panel.sync_friends()
            await panel.task
            self.assertEqual(calls[-1], ('friends', False))

    async def test_capture_reads_pet_profile_only_when_missing_or_stale(self):
        import time
        panel = self.panel
        panel.role = '1'
        panel.friends.addItem('甲', '2')
        profile = dict(target='2', at=time.time()*1000, members=[{'id':21}], weights=[10000])
        calls = []
        async def rpc(op, **kw):
            calls.append(op)
            if op == 'preview':
                return dict(profile=profile, message='已读取鬼仆配置')
            return {}
        with TemporaryDirectory() as folder:
            panel.snapshot_dir = Path(folder)
            self.assertEqual(await panel.ensure_profile(rpc, '2'), '已读取鬼仆配置')
            self.assertEqual(calls, ['preview'])
            self.assertEqual(panel.profiles['2'], profile)
            self.assertTrue((Path(folder) / '1' / 'profiles' / 'pets.json').exists())
            self.assertTrue(panel.friends.itemText(0).endswith('已读鬼仆'))
            self.assertEqual(await panel.ensure_profile(rpc, '2'), '')
            self.assertEqual(calls, ['preview'])
            panel.profiles['2'] = dict(profile, at=0)
            await panel.ensure_profile(rpc, '2')
            self.assertEqual(calls, ['preview', 'preview'])
            self.assertEqual(panel.friends.itemText(0).count('已读鬼仆'), 1)

    async def test_profile_failure_does_not_block_capture(self):
        panel = self.panel
        panel.role = '1'
        async def rpc(op, **kw):
            raise RuntimeError('网络繁忙')
        with TemporaryDirectory() as folder:
            panel.snapshot_dir = Path(folder)
            self.assertIn('网络繁忙', await panel.ensure_profile(rpc, '2'))


class TestStatusPolling(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.panel = FriendSimulationPanel()
        self.panel.role = '1'

    async def test_locked_command_file_skips_one_poll(self):
        from package.plugin_manager import friend_simulation as module
        replies = [PermissionError(5, '拒绝访问'), {'done': True, 'message': 'ok'}]
        async def rpc(op, **kw):
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        strikes = [0]
        self.assertIsNone(await self.panel.poll_status(rpc, 't', strikes))
        self.assertEqual(strikes, [1])
        self.assertEqual((await self.panel.poll_status(rpc, 't', strikes))['message'], 'ok')
        self.assertEqual(strikes, [0])
        async def locked(op, **kw):
            raise PermissionError(5, '拒绝访问')
        strikes = [module.STATUS_LOCK_RETRIES - 1]
        with self.assertRaises(PermissionError):
            await self.panel.poll_status(locked, 't', strikes)


class TestTimingText(unittest.TestCase):
    def test_batch_timing_is_averaged_per_round(self):
        from package.plugin_manager.friend_simulation import timing_text
        text = timing_text({'rounds': 2, 'build': 800, 'ready': 2000, 'forward': 3000, 'cleanup': 200,
                            'prepare': 4, 'idle': 2, 'load': 300, 'slowest': 3400})
        self.assertIn('每局约 3.00 秒', text)
        self.assertIn('等入场 1.00', text)
        self.assertIn('快进战斗 1.50', text)
        self.assertNotIn('准备数据', text)
        self.assertIn('最慢一局 3.40 秒', text)
        self.assertIn('加载模块共 0.30 秒', text)
        self.assertEqual(timing_text(None), '')
        self.assertEqual(timing_text({'rounds': 0}), '')


class TestFailureLogging(unittest.IsolatedAsyncioTestCase):
    async def test_operation_failure_is_logged_with_settings(self):
        panel = FriendSimulationPanel()
        panel.role = '1'
        panel.state = SimpleNamespace(installed='session', closing=False)
        async def rpc(op, **kw):
            raise RuntimeError('游戏没有回应')
        panel.transport = SimpleNamespace(friend_simulation=rpc)
        with self.assertLogs('plugin_manager.friend_simulation', 'ERROR') as logs:
            panel.request('friends')
            await panel.task
        self.assertIn('斗法模拟器操作失败：op=friends', logs.output[0])
        self.assertIn('游戏没有回应', panel.message.text())
