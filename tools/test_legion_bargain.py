"""砍一刀盘点：名单对账、面板显示、名单回退和被动截获触发。"""
import asyncio
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from package.plugin_manager.legion import LegionFeature, LegionPanel
from package.plugin_manager.legion_bargain import GONE, NOT_YET, DONE, tally
from package.plugin_manager.runtime import PluginRuntime

DAY=1766160000000  # 今天 0 点（毫秒）
DATA=dict(ready=True,legionId='42',price=-3,bargained=True,purchased=False,dayStart=DAY,capturedAt=DAY+3600_000,
          records=[dict(roleId='1',name='甲',amount=5),dict(roleId='9',name='已退',amount=4)])
MEMBERS=[dict(id='1',name='甲',fightPower=10),dict(id='2',name='乙',fightPower=300,joinTime=DAY+60_000),
         dict(id='3',name='丙',fightPower=200,joinTime=DAY-2*86400_000)]


def test_tally_lists_missing_first_and_keeps_departed_records():
    rows,stats=tally(DATA,MEMBERS)
    assert [(r['id'],r['status']) for r in rows]==[('2',NOT_YET),('3',NOT_YET),('1',DONE),('9',GONE)]
    assert rows[0]['joinedToday'] and not rows[1]['joinedToday']
    assert stats==dict(members=3,bargained=2,done=1,missing=2,joinedToday=1,amount=9)


def test_panel_shows_missing_and_copies_names(tmp_path):
    app=QApplication.instance() or QApplication([])
    panel=LegionPanel(SimpleNamespace(path=tmp_path/'plugins.json'))
    tab=panel.bargain
    assert panel.tabs.indexOf(tab)>=0 and panel.tabs.tabText(panel.tabs.indexOf(tab))=='砍一刀盘点'
    tab.accept(DATA,MEMBERS)
    assert tab.table.rowCount()==4 and tab.table.item(0,0).text()=='未砍（今日入司）'
    assert '未砍 2' in tab.summary.text() and '名单外已砍 1' in tab.summary.text()
    tab.copy.click()
    assert app.clipboard().text()=='乙、丙'
    tab.accept(dict(ready=False,reason='砍一刀未开放'),[])
    assert tab.table.rowCount()==0 and tab.summary.text()=='砍一刀未开放' and not tab.copy.isEnabled()
    panel.close()


def test_feature_falls_back_to_saved_own_roster(tmp_path):
    app=QApplication.instance() or QApplication([])
    panel=LegionPanel(SimpleNamespace(path=tmp_path/'plugins.json'))
    panel.accept(dict(id='42',name='本阴司',own=True,members=MEMBERS),show=False)
    reads=[]
    class Transport:
        async def legion_bargain_read(self):
            reads.append(1);return dict(DATA)
    feature=LegionFeature(Transport(),SimpleNamespace(installed='s',closing=False),panel)
    feature.scanner.timer.stop()
    async def run():
        assert feature.request_bargain(passive=True)
        await feature.job
    asyncio.run(run())
    assert reads==[1] and panel.bargain.table.rowCount()==4
    assert '本地快照' in panel.bargain.message.text() and '截获于' in panel.bargain.message.text()
    # 未连接：被动触发不提示，手动点击才提示。
    feature.state.installed=None
    assert not feature.request_bargain(passive=True)
    panel.close()


def test_passive_bargain_capture_triggers_read():
    async def run():
        statuses=[dict(installed=True,kinds={}),dict(installed=True,kinds={'bargain':1}),dict(installed=True,kinds={'bargain':1})]
        async def read(op,args):return statuses.pop(0)
        calls=[];busy=[True]
        def request_bargain(*,passive):
            calls.append(passive);return not busy.pop(0) if busy else True
        runtime=SimpleNamespace(_passive_seen=None,state=SimpleNamespace(closing=False,installed='s'),
            session=SimpleNamespace(stale=lambda epoch:False),transport=SimpleNamespace(legion_bargain_read=None),
            legion=SimpleNamespace(job=None,request_bargain=request_bargain),
            season_insight=SimpleNamespace(job=None))
        for _ in range(3):
            await PluginRuntime._poll_passive_capture(runtime,read,1)
        # 第二拍查询正忙未开始，第三拍重试成功。
        assert calls==[True,True]
    asyncio.run(run())
