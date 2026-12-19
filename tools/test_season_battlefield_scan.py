import asyncio
from types import SimpleNamespace

from tools.test_season_legion_statistics import setup, battle
from package.plugin_manager.season_insight import SeasonInsightFeature
from package.plugin_manager.season_legion_statistics import scan_battlefield


class GraphTransport:
    def __init__(self):
        self.calls=[]
        self.fail=False

    async def season_insight(self,op,args):
        self.calls.append((op,dict(args)))
        if op=='legion_roster':return dict(members=[],memberNum=1)
        if op=='statistics':return dict(rows=[dict(id=100005,name='本阴司',score=50,killRoleNum=1,killGuardNum=2,dieNum=0)])
        if op=='reports':
            pid=args['roleId']
            if args['reportFilter']=='guards':
                rows=[dict(battle(0,pid,1,pid),time=i) for i in range(3)]
                return dict(rows=rows,total=len(rows))
            if pid==100004 and self.fail:raise RuntimeError('测试断网')
            # No previews at all: IDs on both attacker and defender still lead
            # to players in successive rounds. A guard must not enter the queue.
            rows={100002:[battle(1,100002,100003,100002)],
                  100003:[battle(2,100004,100003,100004)],
                  100004:[battle(3,100004,100006,100004)],
                  100006:[],100005:[]}[pid]
            return dict(rows=rows,total=len(rows))
        raise AssertionError(op)


def prepare(tmp_path):
    app,panel=setup(tmp_path)
    ranks=panel.cache[panel.account]['ranks']['war']
    ranks['legions'].append(dict(id=42,name='本阴司',memberNum=1))
    transport=GraphTransport()
    feature=SeasonInsightFeature(transport,SimpleNamespace(installed='one',closing=False),panel,None)
    feature.generation=1
    return app,panel,transport,feature


def test_recursive_scan_includes_unaffiliated_and_settlement_players_and_reuses_cache(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        scan=panel.cache[panel.account]['battlefield_scans']['war']
        rows={str(r['id']):r for r in scan['rows']}
        assert set(rows)=={'100002','100003','100004','100005','100006'}
        assert rows['100004']['legionName']=='阴司未知'
        assert rows['100005']['statisticsSource']=='服务端结算'
        assert scan['round']>=3 and scan['complete'] and not scan['failures']
        for scope in ('players', 'guards'):
            report_ids=[args['roleId'] for op,args in transport.calls if op=='reports' and args['reportFilter']==scope]
            assert sorted(report_ids)==[100002,100003,100004,100005,100006]
        roster_indices=[i for i,(op,_) in enumerate(transport.calls) if op=='legion_roster']
        unknown_index=next(i for i,(op,a) in enumerate(transport.calls) if op=='reports' and a['roleId']==100003)
        assert max(roster_indices)<unknown_index
        assert panel.roles.rowCount()==5
        before=len(transport.calls)
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        assert len(transport.calls)==before
        panel.close()
    asyncio.run(run())


def test_scan_rechecks_partial_roster_without_refetching_known_reports(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        original=transport.season_insight
        refreshed=False

        async def fetch(op,args):
            if op=='legion_roster' and args['legionId']==99:
                transport.calls.append((op,dict(args)))
                members=[dict(id='100007',name='新发现成员',legionId=99)] if refreshed else []
                return dict(memberNum=2,members=members)
            if op=='reports' and args['roleId']==100007:
                transport.calls.append((op,dict(args)))
                return dict(rows=[],total=0)
            return await original(op,args)

        transport.season_insight=fetch
        bucket=panel.cache[panel.account]
        args=dict(warId='war',bTimeId=1)
        await scan_battlefield(feature,args,'one',1)
        assert bucket['legion_statistics']['war:99']['complete']
        assert bucket['battlefield_scans']['war']['rosterGaps']==[dict(name='其他阴司',found=1,expected=2)]
        assert '其他阴司 1/2' in panel.message.text()

        refreshed=True
        before=len(transport.calls)
        await scan_battlefield(feature,args,'one',1)
        scan=bucket['battlefield_scans']['war']
        assert not scan['rosterGaps']
        assert any(str(row['id'])=='100007' for row in scan['rows'])
        new_calls=transport.calls[before:]
        assert [a['legionId'] for op,a in new_calls if op=='legion_roster']==[99]
        assert [a['roleId'] for op,a in new_calls if op=='reports']==[100007,100007]
        panel.close()
    asyncio.run(run())


def test_scan_does_not_assign_historical_legion_from_a_report_preview(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        bucket=panel.cache[panel.account]
        bucket['ranks']['war']['roles'].append(dict(id=100003,name='未知阴司',legionId=0,score=20))
        bucket['battlefield_scans']={'war':dict(rows=[dict(id=100003,legionId=0,legionName='阴司未知')])}
        original=transport.season_insight

        async def fetch(op,args):
            page=await original(op,args)
            if op=='reports' and args['roleId']==100004 and args['reportFilter']=='players':
                row=battle(2,100004,100003,100004)
                row['tarRolePreview']=dict(id=100003,legionId=99)
                page['rows'].append(row)
                page['total']+=1
            return page

        transport.season_insight=fetch
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        player=next(r for r in bucket['battlefield_scans']['war']['rows'] if r['id']==100003)
        assert player['legionId'] is None and player['legionName']=='阴司未知'
        assert player['dieNum']==1
        assert not any(str(row['id']) == '100003' for row in bucket['legion_statistics']['war:99']['rows'])
        panel.live_affiliations=lambda account, war: [dict(id=100003,legionId=99,legionName='其他阴司')]
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        assert bucket['battle_affiliations']['war']['100003']==dict(
            legionId='99',legionName='其他阴司',affiliationSource='实战地图')
        assert any(str(row['id']) == '100003' for row in bucket['legion_statistics']['war:99']['rows'])
        panel.close()
    asyncio.run(run())


def test_failure_is_saved_without_retry_loop_and_next_scan_recovers(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        transport.fail=True
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        scan=panel.cache[panel.account]['battlefield_scans']['war']
        assert not scan['complete'] and '100004' in scan['failures']
        assert len([1 for op,a in transport.calls if op=='reports' and a['roleId']==100004])==1
        transport.fail=False
        before=len(transport.calls)
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        scan=panel.cache[panel.account]['battlefield_scans']['war']
        assert scan['complete'] and len(scan['rows'])==5
        assert [a['roleId'] for op,a in transport.calls[before:] if op=='reports']==[100004,100004,100006,100006]
        panel.close()
    asyncio.run(run())


def test_stop_preserves_report_cache_and_scan_can_continue(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        original=transport.season_insight
        async def stop_after_page(op,args):
            result=await original(op,args)
            if op=='reports' and args['reportFilter']=='guards' and args['roleId']==100003:
                feature.request('stop_scan',{})
            return result
        transport.season_insight=stop_after_page
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        bucket=panel.cache[panel.account]
        assert bucket['reports']['war:100003:players']['complete']
        assert not bucket['battlefield_scans']['war']['complete']
        assert '已停止扫描' in panel.message.text()
        transport.season_insight=original
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',feature.generation)
        assert bucket['battlefield_scans']['war']['complete']
        assert len([1 for op,a in transport.calls if op=='reports' and
                    a['roleId']==100003 and a['reportFilter']=='players'])==1
        panel.close()
    asyncio.run(run())


def test_refresh_button_reads_ranks_without_battlefield_scan_and_syncs(tmp_path):
    """全场扫描已永久停用：读取 / 刷新只读排名（被动截获的数据），读到即同步阴司，不逐人拉战报。"""
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        original=transport.season_insight
        ranks=panel.cache[panel.account]['ranks']['war']
        ops=[];payloads=[];panel.sync_requested.connect(payloads.append)
        async def fetch(op,args):
            ops.append(op)
            if op=='open_view':
                assert args['view'] in ('ranks','history')
                return {'opened':True}
            if op=='history':return dict(account=panel.account,rows=[dict(warId='war',bTimeId=1,name='血月')])
            if op=='ranks':return ranks
            return await original(op,args)
        transport.season_insight=fetch
        panel.set_ready(True)
        panel.refresh.click()
        await feature.job
        await asyncio.sleep(0)  # pending ranks read is dispatched after history releases the read slot
        await feature.job
        assert ops==['open_view','history','ranks']
        assert 'war' not in panel.cache[panel.account].get('battlefield_scans',{})
        assert len(payloads)==1 and payloads[0]['auto']
        assert panel.stop_scan.isHidden()
        # 旧的 scan 入口也只按排名处理
        feature.request('scan',dict(warId='war',bTimeId=1,name='血月',live=True))
        await feature.job
        assert ops[-1]=='ranks' and 'war' not in panel.cache[panel.account].get('battlefield_scans',{})
        panel.close()
    asyncio.run(run())


def test_finished_scan_auto_syncs_every_legion_and_stopped_scan_does_not(tmp_path):
    async def run():
        app,panel,transport,feature=prepare(tmp_path)
        payloads=[];panel.sync_requested.connect(payloads.append)
        feature.generation=2  # 已被停止的扫描不能触发同步
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        assert payloads==[]
        feature.generation=1
        await scan_battlefield(feature,dict(warId='war',bTimeId=1),'one',1)
        assert len(payloads)==1 and payloads[0]['auto'] and payloads[0]['account']==panel.account
        synced={str(g['id']):{m['id'] for m in g['members']} for g in payloads[0]['groups']}
        assert synced['99']>={100002} and '42' in synced
        panel.close()
    asyncio.run(run())
