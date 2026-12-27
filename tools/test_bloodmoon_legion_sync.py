import asyncio
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QListWidget
from package.plugin_manager.legion_scan_store import LegionScanStore
from package.plugin_manager.legion_scan import LegionScanPanel,LegionScanner
from package.plugin_manager.legion import COLUMNS, LegionFeature, LegionPanel
from package.plugin_manager.season_insight import SeasonInsightPanel
from package.plugin_manager.store import PluginConfigStore
from package.plugin_manager.runtime import PluginRuntime

@pytest.fixture(scope='module')
def app():return QApplication.instance() or QApplication([])

def groups():
    return [{'id':'42','name':'血月阴司','members':[{'id':12000100,'name':'旧名字','fightPower':100,'sName':'540服'}, {'id':12000101,'name':'另一人'}]}]


def test_historical_affiliation_backfills_from_battle_evidence_and_keeps_each_war_separate():
    from package.plugin_manager.season_affiliation import (
        LIVE, RANK, backfill_affiliations, battle_affiliation, remember_affiliations,
    )

    bucket = {
        'wars': {'first': {'legionId': 42}},
        'activity_wars': {'first': {'rows': [{'id': 12000100}]}},
        'ranks': {'first': {'roles': [{'id': 12000100, 'legionId': 77}],
                            'legions': [{'id': 42, 'name': '结算阴司'}]},
                  'second': {'roles': [{'id': 12000100, 'legionId': 77, 'legionName': '参赛阴司'}]}},
        'legion_statistics': {'first:77': {'warId': 'first', 'legionId': 77, 'rows': [
            {'id': 12000101, 'membershipSource': '当前阴司预览', 'legionId': 77}]}},
    }
    assert backfill_affiliations(bucket)
    assert battle_affiliation(bucket, 'first', 12000100) == dict(
        legionId='42', legionName='结算阴司', affiliationSource='本场结算')
    assert battle_affiliation(bucket, 'first', 12000101)['legionId'] is None
    assert not remember_affiliations(bucket, 'second', [{'id': 12000100, 'legionId': 66}], RANK)
    assert battle_affiliation(bucket, 'second', 12000100)['legionId'] == '77'
    assert remember_affiliations(bucket, 'second', [{'id': 12000100, 'legionId': 83}], LIVE)
    assert battle_affiliation(bucket, 'second', 12000100)['legionId'] == '83'
    assert battle_affiliation(bucket, 'first', 12000100)['legionId'] == '42'
    assert not backfill_affiliations(bucket)


def test_historical_inference_uses_battle_opponents_and_three_independent_guard_kills():
    from package.plugin_manager.season_affiliation import RANK, battle_affiliation, remember_affiliations
    from package.plugin_manager.season_affiliation_inference import refresh_inferences

    war = 'match'
    anchors = [dict(id=12000100, legionId=42, legionName='甲', sName='540服'),
               dict(id=12000101, legionId=43, legionName='乙', sName='540服'),
               dict(id=12000102, legionId=44, legionName='丙', sName='541服')]
    bucket = {'ranks': {war: {'roles': anchors}}, 'reports': {}}
    remember_affiliations(bucket, war, anchors, RANK)

    def guard(pid, time, place='金鼎'):
        return dict(battleId=0, time=time, place=place, buildingId=4, winRoleId=pid,
                    roleInfo=dict(roleId=pid), tarRoleInfo=dict(roleId=1),
                    rolePreview=dict(sName='540服', legionId=999))

    fights = [dict(roleInfo=dict(roleId=12000200), tarRoleInfo=dict(roleId=12000100),
                   rolePreview=dict(sName='540服', legionId=42)),
              dict(roleInfo=dict(roleId=12000203), tarRoleInfo=dict(roleId=12000100),
                   rolePreview=dict(sName='541服'))]
    matches = [10000, 30000, 50000]
    evidence = [guard(12000100,t) for t in matches]
    subject = [guard(12000201,t+5000) for t in matches]
    too_few = [guard(12000202,t+3000) for t in matches[:2]]
    bucket['reports'][war+':summary'] = dict(rows=fights + evidence + subject + too_few*3)
    assert refresh_inferences(bucket, war)
    result = bucket['battle_affiliation_inferences'][war]
    assert result['12000200']['legionId']=='43'
    assert result['12000200']['affiliationSource']=='同区服与交战排除'
    assert result['12000201']['legionId']=='42'
    assert result['12000201']['affiliationEvidence']['guardMatches']==3
    assert '12000202' not in result
    assert result['12000203']['legionId']=='44'
    assert battle_affiliation(bucket,war,12000201)['legionId'] is None
    assert battle_affiliation(bucket,war,12000201,include_inferred=True)['affiliationInferred']
    bucket['reports'][war+':other'] = dict(rows=[guard(12000101,t) for t in matches])
    assert refresh_inferences(bucket, war)
    assert '12000201' not in bucket['battle_affiliation_inferences'][war]


def test_live_roster_is_independent_of_flag_snapshots_and_retains_match_name(tmp_path):
    async def run():
        db=LegionScanStore(tmp_path/'scan.db')
        calls=[]
        rows=[dict(id=12000100,name='参战名字',legionId=42,legionName='参战阴司',sId=540),
              dict(id=12000101,name='无归属玩家',legionId=None,legionName='')]
        async def observe(op,args):
            calls.append((op,args))
            return dict(warId='first',rows=rows)
        polled=[]
        async def poll_passive(read,epoch):polled.append(epoch)
        runtime=SimpleNamespace(_next_bloodmoon_roster=0,transport=SimpleNamespace(season_insight=observe),
            state=SimpleNamespace(closing=False),session=SimpleNamespace(stale=lambda epoch:False),
            legion=SimpleNamespace(scanner=SimpleNamespace(db=db)),_poll_passive_capture=poll_passive)
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,10)
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,11)
        assert calls==[('live_roster',{})] and polled==[1]
        changed=dict(rows[0],name='新名字',legionId=43,legionName='新阴司')
        db.save_bloodmoon_participants('first',[changed])
        db.save_bloodmoon_participants('second',[changed])
        restored=LegionScanStore(db.path)
        first={r['id']:r for r in restored.bloodmoon_affiliations('first')}
        assert first[12000100]['name']=='参战名字' and first[12000100]['legionId']=='42'
        assert first[12000101]['legionId'] is None
        assert restored.bloodmoon_affiliations('second')[0]['name']=='新名字'
        assert restored.bloodmoon_affiliations('second')[0]['legionId']=='43'
        assert not LegionScanStore(db.path,'douyin').bloodmoon_affiliations('first')
    asyncio.run(run())

def test_match_result_reaches_the_relations_panel_outside_the_battlefield():
    async def run():
        match=dict(day='2026-12-26',bTimeId=1,warId='w',selfId=1,rows=[dict(id=2,name='甲',members=5)])
        packets=[dict(status={},match=match,roster=None),dict(status={},match=None,matchError='x',roster=None)]
        async def capture():return packets.pop(0)
        async def poll_passive(read,epoch):pass
        async def insight(op,args):raise AssertionError(op)
        got,missing=[],[]
        runtime=SimpleNamespace(_next_bloodmoon_roster=0,transport=SimpleNamespace(season_insight=insight,season_capture=capture),
            state=SimpleNamespace(closing=False),session=SimpleNamespace(stale=lambda epoch:False),
            season=SimpleNamespace(set_match=got.append,note_match_missing=lambda reason,level:missing.append(reason['error'])),_poll_passive_capture=poll_passive)
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,10)
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,20)
        assert got==[match] and missing==['x']
    asyncio.run(run())


def test_import_persistent_idempotent_preserves_live_data_and_no_ranges(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    db.record(12000100,dict(id=12000100,name='新名字',fightPower=999,legionId='77',legionName='新阴司',sName='540服'))
    assert db.import_bloodmoon(groups())==2
    assert db.import_bloodmoon(groups())==2
    assert db.tasks()==[] and not db.queued_members(10)
    db=LegionScanStore(db.path)
    with db.connect() as con:
        row=con.execute('SELECT name,power,legion_id FROM scan_players').fetchone()
    assert tuple(row)==('新名字',999,'77')
    assert db.find_bloodmoon_legion('血月阴司')=={'id':'42','name':'血月阴司'}
    assert [(r['id'],r['needs_refresh']) for r in db.bloodmoon_members('42')]==[(12000100,0),(12000101,1)]
    assert not LegionScanStore(db.path,platform='douyin').bloodmoon_members('42')

def test_import_ignores_unrelated_player_fields(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    rows=groups();rows[0]['members'][1]['fightPower']='broken'
    assert db.import_bloodmoon(rows)==2
    assert db.tasks()==[] and not db.queued_members(10)
    assert all(r['power'] is None and r['name'] is None for r in db.bloodmoon_members('42'))


def test_legacy_bloodmoon_task_members_remain_searchable(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    with db.connect() as con:
        con.execute('DROP TABLE scan_bloodmoon_members')
        con.execute('''INSERT INTO scan_tasks(id,platform,legion_id,name,seed_low,seed_high,
            range_low,range_high,created_at,source) VALUES(1,'wechat','42','旧阴司',12000100,
            12000100,12000100,12000100,'2000-01-01','bloodmoon')''')
        con.execute('INSERT INTO scan_task_players VALUES(1,12000100)')
    db=LegionScanStore(db.path)
    assert db.find_bloodmoon_legion('旧阴司')['id']=='42'
    assert [r['id'] for r in db.bloodmoon_members('42')]==[12000100]


def test_live_probe_shares_player_index_without_starting_ranges_or_replacing_affiliation(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    db.record(12000100,dict(id=12000100,name='玩家资料姓名',fightPower=999,legionId='77',legionName='当前阴司'))
    groups=[dict(legionId=42,title='本场阴司',members=[dict(roleId=12000100,name='战场姓名',power=120,flagId=7),
                                                     dict(roleId=12000101,name='新玩家',power=200,flagId=0)])]
    assert db.save_bloodmoon_probe('w',groups)=={}
    db.save_bloodmoon_profile_power('w',12000100,456)
    assert db.save_bloodmoon_probe('w',groups)=={12000100:456}
    assert db.tasks()==[] and not db.queued_members(10)
    with db.connect() as con:
        player=con.execute('SELECT name,legion_id,power FROM scan_players WHERE id=12000100').fetchone()
        observation=con.execute('SELECT legion_id,flag_id,battle_power,profile_power FROM scan_bloodmoon_players WHERE pid=12000100').fetchone()
        assert tuple(player)==('玩家资料姓名','77',456)
        assert tuple(observation)==('42',7,120,456)
        assert con.execute('SELECT power FROM scan_players WHERE id=12000101').fetchone()[0]==200
    assert LegionScanStore(db.path,'androws').save_bloodmoon_probe('w',[])=={}
    changed=[dict(legionId=77,title='当前阴司',members=[dict(roleId=12000100,name='战场姓名',power=120)])]
    db.save_bloodmoon_probe('w',changed)
    db.save_bloodmoon_probe('w2',changed)
    restored=LegionScanStore(db.path)
    assert {r['id']: r['legionId'] for r in restored.bloodmoon_affiliations('w')}[12000100]=='42'
    assert restored.bloodmoon_affiliations('w2')==[dict(id=12000100,legionId='77',legionName='当前阴司')]
    assert not LegionScanStore(db.path,'androws').bloodmoon_affiliations('w')

def test_import_existing_scan_keeps_cursor(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    info=dict(id='42',name='阴司',members=[dict(id=12000100+i,job=j) for i,j in enumerate((1,2,2))])
    db.import_bloodmoon(groups())
    task=db.create_task(info)
    assert task['source']=='scan' and task['cursor']==0
    assert db.candidate(task)==12000100
    db.record(12000100,dict(id=12000100,legionId='42'),task)
    db.import_bloodmoon(groups())
    assert db.tasks()[0]['cursor']==1

def test_button_selected_and_whole_battle_scope(app,tmp_path):
    panel=SeasonInsightPanel(PluginConfigStore(tmp_path/'plugins.json'))
    panel.account='微信:1:42';panel.war={'warId':'w'}
    panel.cache[panel.account]={'ranks':{'w':{'legions':[{'id':42,'name':'甲'}], 'roles':[{'id':12000100,'legionId':42},{'id':12000110,'legionId':43}]}},
        'legion_statistics':{'w:42':dict(warId='w',legionId=42,legionName='甲',rows=[{'id':12000101}]),
        'other:42':dict(warId='other',legionId=42,rows=[{'id':12000999}])}}
    panel.live_affiliations=lambda account,war: [dict(id=12000111,legionId=42,legionName='甲',name='仅地图出现')]
    payloads=[];panel.sync_requested.connect(payloads.append)
    panel.selected_legion={'id':42};panel.sync_legion.click()
    assert len(payloads)==1
    assert payloads[-1]['groups'][0]['members']==[{'id':12000100},{'id':12000111}]
    panel.selected_legion=None;panel.sync_legion.click()
    assert {str(g['id']) for g in payloads[-1]['groups']}=={'42','43'}
    panel.close()


def test_sync_uses_explicit_report_membership_without_guessing_from_conflicts():
    from package.plugin_manager.season_affiliation import sync_affiliations

    def report(pid,legion,preview_id=None):
        return dict(roleInfo={'roleId':pid},rolePreview={'id':preview_id or pid,'legionId':legion})

    bucket={'battle_affiliations':{'w':{'12000100':{'legionId':'42'}}},'reports':{
        'w:12000100:players':{'rows':[report(12000100,99),report(12000101,42),report(12000102,42),
                                    report(12000102,99),report(12000103,42,12000104)]},
        'other:12000100:players':{'rows':[report(12000105,42)]}}}
    assert {pid:row['legionId'] for pid,row in sync_affiliations(bucket,'w')}=={
        '12000100':'42','12000101':'42'}

def test_search_displays_imported_members_without_per_member_requests(app,tmp_path):
    """阴司透视查询只发阴司预览这一个请求；不再逐个成员发好友查询 / 玩家详情（降低服务器负载）。"""
    async def run():
        panel=LegionPanel(PluginConfigStore(tmp_path/'plugins.json'))
        calls=[]
        async def lookup(op,ids):
            calls.append((op,ids));return []
        async def read(lid):
            assert lid=='own'
            return dict(id='42',own=True,name='最新阴司',members=[dict(id='12000100',name='预览成员')],memberNum=2)
        state=SimpleNamespace(installed=None,closing=False)
        feature=LegionFeature(SimpleNamespace(legion_scan_call=lookup,legion_read=read),state,panel)
        scanner=feature.scanner
        scanner.import_bloodmoon(groups())
        assert not scanner.enabled
        feature.request('血月阴司')
        assert panel.table.rowCount()==2 and not calls
        state.installed='s'
        feature.request('血月阴司')
        await feature.job
        assert calls==[]
        assert panel.table.rowCount()==1
        source=next(i for i,(key,_) in enumerate(COLUMNS) if key=='membershipSource')
        assert panel.table.item(0,source).text()=='本阴司界面'
        assert panel.tabs.indexOf(panel.scan)==-1,'区段扫描页不再显示'
        panel.close()
    asyncio.run(run())


def test_passive_capture_triggers_reads_only_when_new_data_arrives():
    async def run():
        statuses=[dict(installed=True,kinds={'boss':1}),dict(installed=True,kinds={'boss':1}),
                  dict(installed=True,kinds={'boss':2,'activity':3}),dict(installed=True,kinds={'boss':2,'activity':3,'ranks':4})]
        async def read(op,args):
            assert op=='passive';return statuses.pop(0)
        boss=[];insight_ops=[];refreshed=[]
        legion=SimpleNamespace(job=None,request_boss=lambda *, passive:boss.append(int(passive)))
        insight=SimpleNamespace(job=None,request=lambda op,args:insight_ops.append(op),
            panel=SimpleNamespace(refresh_history=lambda:refreshed.append(1)))
        runtime=SimpleNamespace(_passive_seen=None,state=SimpleNamespace(closing=False,installed='s'),
            session=SimpleNamespace(stale=lambda epoch:False),transport=SimpleNamespace(legion_boss_read=None),
            legion=legion,season_insight=insight)
        for _ in range(4):
            await PluginRuntime._poll_passive_capture(runtime,read,1)
        # 第一拍只记起点；没有变化不读；变化后各读一次；忙时（这里不忙）留到下一拍。
        assert boss==[1] and insight_ops==['activity'] and refreshed==[1]
    asyncio.run(run())


def test_runtime_platform_guard_and_sync_feedback(app,tmp_path):
    panel=SeasonInsightPanel(PluginConfigStore(tmp_path/'plugins.json'))
    scan=LegionScanPanel(tmp_path/'scan.db')
    scanner=LegionScanner(SimpleNamespace(platform_name='微信'),SimpleNamespace(installed=None,closing=False),scan)
    scanner.timer.stop()
    runtime=SimpleNamespace(window=SimpleNamespace(pages={'season_insight':panel}),legion=SimpleNamespace(scanner=scanner),platform_name='微信')
    PluginRuntime.sync_season_members(runtime,dict(account='抖音:1:42',groups=groups()))
    assert not scanner.db.tasks() and '不一致' in panel.message.text()
    PluginRuntime.sync_season_members(runtime,dict(account='微信:1:42',groups=groups()))
    assert len(scanner.db.bloodmoon_members('42'))==2 and '2 名' in panel.message.text()
    assert not scanner.db.tasks() and not scanner.enabled
    panel.close();scan.close()


def test_auto_sync_appends_feedback_and_adds_legions_to_search_history(app,tmp_path):
    panel=SeasonInsightPanel(PluginConfigStore(tmp_path/'plugins.json'))
    legion=LegionPanel(PluginConfigStore(tmp_path/'legion.json'))
    legion.accept(dict(id='42',name='已查过的阴司',members=[{'id':12000100,'name':'预览'}]))
    saved_at=legion.history.rows['42']['saved_at']
    scanner=LegionScanner(SimpleNamespace(platform_name='微信'),SimpleNamespace(installed=None,closing=False),legion.scan)
    scanner.timer.stop()
    runtime=SimpleNamespace(window=SimpleNamespace(pages={'season_insight':panel}),
                            legion=SimpleNamespace(scanner=scanner,panel=legion),platform_name='微信')
    panel.message.setText('全场扫描结束')
    rows=groups()+[{'id':'43','name':'新阴司','members':[{'id':12000200}]}]
    PluginRuntime.sync_season_members(runtime,dict(account='微信:1:42',groups=rows,auto=True))
    assert panel.message.text().startswith('全场扫描结束\n') and '2 个阴司、3 名' in panel.message.text()
    history={str(row['id']):row for _,row in legion.history.searches(legion.scan.db.platform)}
    assert set(history)=={'42','43'}
    assert history['42']['name']=='已查过的阴司' and history['42']['saved_at']==saved_at
    assert history['42']['members']==[{'id':12000100,'name':'预览'}]
    assert history['43']['name']=='新阴司' and history['43']['members']==[]
    assert {legion.selector.itemData(i) for i in range(legion.selector.count())}=={'42','43'}
    legion.close();panel.close()
