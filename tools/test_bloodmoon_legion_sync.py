import asyncio
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication
from package.plugin_manager.legion_scan_store import LegionScanStore
from package.plugin_manager.legion_scan import LegionScanPanel,LegionScanner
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
        runtime=SimpleNamespace(_next_bloodmoon_roster=0,transport=SimpleNamespace(season_insight=observe),
            state=SimpleNamespace(closing=False),session=SimpleNamespace(stale=lambda epoch:False),
            legion=SimpleNamespace(scanner=SimpleNamespace(db=db)))
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,10)
        await PluginRuntime._capture_bloodmoon_roster(runtime,1,11)
        assert calls==[('live_roster',{})]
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

def test_import_persistent_idempotent_preserves_live_data_and_no_ranges(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    db.record(12000100,dict(id=12000100,name='新名字',fightPower=999,legionId='77',legionName='新阴司'))
    assert db.import_bloodmoon(groups())==2
    assert db.import_bloodmoon(groups())==2
    task=db.tasks()[0]
    assert task['source']=='bloodmoon' and db.candidate(task) is None
    live=db.members(task['id'],'77')[0]
    assert live['name']=='新名字' and live['power']==999
    assert len(db.queued_members(10))==1
    db=LegionScanStore(db.path)
    assert len(db.tasks())==1 and db.candidate(db.tasks()[0]) is None
    assert db.stale_marked_player()['id']==12000101
    with db.connect() as con:
        con.execute("UPDATE scan_players SET checked_at='2000-01-01'")
    # Imported members remain watched after moving to an unmarked low-power legion.
    assert db.stale_marked_player()['id']==12000100
    assert not LegionScanStore(db.path,platform='douyin').tasks()

def test_import_transaction_rolls_back_invalid_power(tmp_path):
    db=LegionScanStore(tmp_path/'scan.db')
    rows=groups();rows[0]['members'][1]['fightPower']='broken'
    with pytest.raises(ValueError):db.import_bloodmoon(rows)
    assert db.tasks()==[] and not db.queued_members(10)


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

def test_import_existing_scan_keeps_cursor_and_can_promote_import(tmp_path):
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
    payloads=[];panel.sync_requested.connect(payloads.append)
    panel.selected_legion={'id':42};panel.sync_legion.click()
    assert len(payloads)==1
    assert {r['id'] for r in payloads[-1]['groups'][0]['members']}=={12000100}
    panel.selected_legion=None;panel.sync_legion.click()
    assert {str(g['id']) for g in payloads[-1]['groups']}=={'42','43'}
    panel.close()

def test_scheduler_updates_imported_members_and_daily_rechecks(app,tmp_path):
    async def run():
        panel=LegionScanPanel(tmp_path/'scan.db')
        calls=[]
        async def lookup(op,ids):
            pids=ids if isinstance(ids,list) else [ids]
            calls.extend(pids)
            values=[dict(id=int(pid),name='最新玩家',fightPower=123,legionId='42') for pid in pids]
            return [dict(id=pid,value=value) for pid,value in zip(pids,values)] if isinstance(ids,list) else values[0]
        async def read(lid):return dict(id=lid,name='最新阴司',members=[],fightPower=1)
        scanner=LegionScanner(SimpleNamespace(legion_scan_call=lookup,legion_read=read),SimpleNamespace(installed='s',closing=False),panel)
        scanner.timer.stop()
        scanner.import_bloodmoon(groups())
        assert scanner.enabled
        await scanner.step()
        assert len(calls)==2 and not scanner.db.queued_members(10)
        await scanner.step() # refresh legion
        await scanner.step() # today's members skipped; no range scan
        assert len(calls)==2
        with scanner.db.connect() as con:con.execute("UPDATE scan_players SET checked_at='2000-01-01'")
        await scanner.step()
        assert len(calls)==3
        panel.close()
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
    assert len(scanner.db.tasks())==1 and '2 名' in panel.message.text()
    panel.close();scan.close()
