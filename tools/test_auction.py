import asyncio
import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from package.plugin_manager.auction import AuctionPanel
from package.plugin_manager import build_info
from package.plugin_manager.transport import PluginTransport
from package.plugin_manager.store import PluginConfigStore
from package.plugin_manager.window import PluginWindow
from tools import build_exe


def test_poll_snapshot_is_independent_and_limited_to_requested_sections(tmp_path):
    store = PluginConfigStore(tmp_path / "poll.json")
    data = store.snapshot("ui", "daily")
    assert set(data) == {"ui", "daily"}
    data["daily"]["tasks"].clear()
    assert store.snapshot()["daily"]["tasks"]


def test_hidden_auction_reuses_cells_and_resumes_clock(tmp_path):
    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / "panel.json")
    store.set_ui_flag("auction_poll", True)
    panel = AuctionPanel(store)
    panel.set_ready(True)
    row = dict(key="1:0", name="A", price=100, start=20000, id=1)
    panel.show_status(dict(rows=[row], now=1000))
    first = panel.table.item(0, 1)
    panel.show_status(dict(rows=[row], now=2000))
    assert panel.table.item(0, 1) is first
    assert not panel.timer.isActive()
    panel.show()
    app.processEvents()
    assert panel.timer.isActive()
    panel.hide()
    assert not panel.timer.isActive()
    panel.show_status(dict(rows=[dict(row, price=101)], now=3000))
    assert panel.table.item(0, 2).text() == "101"
    panel.deleteLater()
    app.processEvents()


def test_auction_panel(tmp_path):
    app=QApplication.instance() or QApplication([])
    store=PluginConfigStore(tmp_path/"auction.json");store.set_ui_flag("auction_poll",True)
    p=AuctionPanel(store);p.set_ready(True)
    rows=[dict(key='7:0',name='拍品甲',price=100,id=1000000,start=11000,preview=True,result=-1),dict(key='8:0',name='拍品乙',price=200,id=1000001,start=11000,preview=True,result=-1)]
    p.show_status(dict(visible=True,now=10000,rows=rows,jobs=[],running=False))
    for i in range(2):p.table.item(i,0).setCheckState(Qt.Checked)
    calls=[];p.requested.connect(lambda op,args:calls.append((op,args)))
    p.start.click();assert calls==[('arm',{'keys':['7:0','8:0']})]
    p.show_status(dict(visible=True,now=10100,rows=rows,jobs=[],running=True))
    assert len(p.checked)==2 and not p.start.isEnabled()
    p.stop.click();assert calls[-1]==('stop',{})
    assert p.table.item(0,5).text()=='—'
    p.set_ready(False);assert not p.start.isEnabled() and not p.stop.isEnabled()
    p.timer.stop();p.deleteLater();app.processEvents()


def test_catalog_can_start_before_listing_and_keeps_selection_locked(tmp_path):
    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / 'auction.json')
    store.set_ui_flag('auction_poll', True)
    p = AuctionPanel(store)
    p.set_ready(True)
    item = dict(key='7:3', name='鬼术秘典', price=1500)
    p.show_status(dict(visible=False, catalog=[item], rows=[]))
    assert not p.start.isEnabled()
    p.table.item(0, 0).setCheckState(Qt.Checked)
    calls = []
    p.requested.connect(lambda op, args: calls.append((op, args)))
    p.start.click()
    assert calls == [('arm', {'keys': [dict(item, price='1500')]})]
    p.show_status(dict(waiting=True, visible=False, rows=[]))
    assert p.waiting and not p.running and not p.start.isEnabled()
    assert not p.table.item(0, 0).flags() & Qt.ItemIsUserCheckable
    p.stop.click()
    assert calls[-1] == ('stop', {})
    p.show_status(dict(waiting=False, rows=[]))
    assert p.start.isEnabled()
    p.deleteLater()
    app.processEvents()


def test_daily_prepares_both_auction_tabs_at_one_minute(tmp_path):
    from datetime import datetime
    from types import SimpleNamespace
    from package.daily_tasks.scheduler import BEIJING, TaskContext
    from package.plugin_manager.automation import AutomationScheduler

    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / 'config.json')
    window = PluginWindow(store)
    calls = []
    remaining = {'war': 61, 'theater': 62}

    def snapshot(kind, visible=False):
        plan = dict(levels=[dict(id=1, name='初级战场', lots=[7], tiers=[])],
                    items={'7': dict(name='测试商品', price=8)}, myLevel=1, myPoints=0)
        return dict(visible=visible, now=1000, nextOpen=1000+1000*remaining[kind], rows=[],
                    catalog=[dict(key='7:0', name='测试商品', price=8)],
                    **({'plan': plan} if kind == 'theater' else {}))

    async def prepare(op, payload, *, kind):
        calls.append((op, kind))
        return snapshot(kind, visible=True)

    scheduler = AutomationScheduler(SimpleNamespace(auction_call=prepare), SimpleNamespace(), window)
    for page, key in (('auction', 'auction_prepare'), ('fengdu_auction', 'fengdu_auction_prepare')):
        assert key in window.task_panels
        store.set_task_enabled(key, True)
        panel = window.pages[page]
        panel.set_ready(True)
        panel.show_status(snapshot(panel.kind))
        panel.table.item(0, 0).setCheckState(Qt.Checked)
    assert PluginConfigStore(store.path).snapshot()['auction']['theater']['selected'] == ['7:0']
    assert scheduler.pick(datetime.now(BEIJING)) is None
    for page, key in (('auction', 'auction_prepare'), ('fengdu_auction', 'fengdu_auction_prepare')):
        panel = window.pages[page]
        remaining[panel.kind] = 60
        panel.show_status(snapshot(panel.kind))
        assert scheduler.pick(datetime.now(BEIJING)) == key
        context = TaskContext(scheduler.daily_config().tasks[key], None, lambda: False)
        assert asyncio.run(scheduler.handle(key).run(context)).status == 'success'
        assert panel.checked == {'7:0'}
        assert scheduler.pick(datetime.now(BEIJING)) is None
    assert calls == [('prepare', 'war'), ('prepare', 'theater')]
    window.deleteLater()
    app.processEvents()


def test_release_hidden(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(build_info,'_CACHED',build_info.BuildInfo('release', 'test'))
    w=PluginWindow(PluginConfigStore(tmp_path/'config.json'))
    assert 'auction' not in w.pages and 'auction' not in w.items
    # 发行版保留酆都拍卖，拍卖助手根节点缺失时提升为顶层。
    assert 'fengdu_auction' in w.pages and w.items['fengdu_auction'].parent() is None
    w.deleteLater();app.processEvents()
    class Dummy:pass
    try:asyncio.run(PluginTransport.auction_call(Dummy(),'status'))
    except RuntimeError as exc:assert '发行版' in str(exc)
    else:raise AssertionError('release transport must reject war auction calls')
    assert asyncio.run(PluginTransport.auction_call(SimpleNamespace(connected=False,context_id=None),'status',kind='theater')) is None
    from package.plugin_manager import feature_flags
    assert feature_flags.task_enabled('fengdu_auction_prepare') and not feature_flags.task_enabled('auction_prepare')


def test_build_excludes_release_script(tmp_path):
    for mode in ('release','debug'):
        info=tmp_path/'build.json';info.write_text(json.dumps({'mode':mode}),encoding='utf-8')
        command=build_exe.build_command(windowed=True,onefile=False,exclude_frida=True,keep_cryptography=True,features_file=None,build_file=info,release=mode=='release')
        assert any('auction_runtime.js' in part for part in command)


def test_modified_python_syntax():
    root=Path(__file__).resolve().parents[1]
    for name in ['package/plugin_manager/auction.py','package/plugin_manager/window.py','package/plugin_manager/runtime.py','package/plugin_manager/transport.py','tools/build_exe.py']:
        ast.parse((root/name).read_text(encoding='utf-8'))


def test_audit_persists_once(caplog):
    from package.plugin_manager.auction import AuctionFeature
    from types import SimpleNamespace
    app=QApplication.instance() or QApplication([])
    panel=AuctionPanel()
    feature=AuctionFeature(None,SimpleNamespace(installed=True,closing=False),panel)
    events=[dict(traceId='test-trace',seq=i+1,kind=kind,wallTime=100+i,serverTime=200+i) for i,kind in enumerate(['arm','list-send','list-reply','matched','buy-send','buy-reply','complete'])]
    result=dict(visible=False,rows=[],jobs=[],running=False,now=100,audit=events)
    with caplog.at_level('INFO',logger='plugin_manager'):
        feature._accept(result)
        feature._accept(result)
    messages=[record.message for record in caplog.records if '拍卖助手事件：' in record.message]
    assert len(messages)==len(events)
    for kind in ['list-send','list-reply','matched','buy-send','buy-reply','complete']:
        assert any(kind in message for message in messages)
    panel.timer.stop();panel.deleteLater();app.processEvents()


def test_fengdu_root_switch_is_independent_and_dispatches_theater(tmp_path):
    from package.plugin_manager.auction import AuctionFeature
    from types import SimpleNamespace
    app=QApplication.instance() or QApplication([])
    store=PluginConfigStore(tmp_path/'config.json')
    window=PluginWindow(store)
    panel=window.pages['fengdu_auction']
    assert window.items['fengdu_auction'].text(0)=='酆都拍卖'
    assert not store.snapshot()['ui']['fengdu_auction_poll']
    panel.fengdu_auction_poll.setChecked(True)
    assert store.snapshot()['ui']['fengdu_auction_poll']
    assert not store.snapshot()['ui']['auction_poll']
    calls=[]
    async def call(op,args,*,kind='war'):
        calls.append((op,kind));return dict(visible=False,rows=[],jobs=[],now=0)
    feature=AuctionFeature(SimpleNamespace(auction_call=call),SimpleNamespace(installed='s',closing=False),panel)
    async def run():
        await feature.poll()
        panel.fengdu_auction_poll.setChecked(False)
        await feature.poll();await feature.poll()
        assert calls==[('status','theater'),('stop','theater')]
        assert not panel.timer.isActive()
    asyncio.run(run())
    window.deleteLater();app.processEvents()


def test_fengdu_douyin_transport_routes_kind_and_rejects_invalid_operations(monkeypatch):
    from package.plugin_manager.douyin import DouyinTransport
    from types import SimpleNamespace
    import pytest
    calls=[]
    async def rpc(op,args,**kwargs):calls.append((op,args));return {'ok':True}
    async def run():
        fake=SimpleNamespace(_rpc=rpc)
        await DouyinTransport.auction_call(fake,'arm',{'keys':['7:0']},kind='theater')
        assert calls==[('auction-call',{'op':'arm','keys':['7:0'],'kind':'theater'})]
        with pytest.raises(ValueError):await DouyinTransport.auction_call(fake,'other',kind='theater')
        monkeypatch.setattr(build_info,'_CACHED',build_info.BuildInfo('release', 'test'))
        with pytest.raises(RuntimeError,match='发行版'):await DouyinTransport.auction_call(fake,'status',kind='war')
        await DouyinTransport.auction_call(fake,'status',kind='theater')
        assert calls[-1]==('auction-call',{'op':'status','keys':[],'kind':'theater'})
    asyncio.run(run())


PLAN = dict(levels=[dict(id=1, name='初级战场', lots=[3001, 3002], tiers=[dict(num=10000, lots=[4004, 4006, 4006]), dict(num=20000, lots=[4006, 4007])]),
                    dict(id=4, name='王者战场', lots=[3001, 3002, 3002], tiers=[dict(num=10000, lots=[4005])])],
            items={str(i): dict(name=f'拍品{i}', price=1000 + i) for i in (3001, 3002, 4004, 4005, 4006, 4007)},
            myLevel=1, myPoints=25000)


def test_theater_catalog_is_cumulative_by_points_and_level(tmp_path):
    from package.plugin_manager.auction import theater_catalog
    app = QApplication.instance() or QApplication([])
    store = PluginConfigStore(tmp_path / 'config.json')
    panel = AuctionPanel(store, kind='theater')
    panel.show_status(dict(visible=False, now=0, rows=[], plan=PLAN))
    # 自动：初级战场 + 累计25000 → 战场拍品 + 1万档 + 2万档（同 cfgId 按序号展开）
    assert list(panel.catalog) == ['3001:0', '3002:0', '4004:0', '4006:0', '4006:1', '4006:2', '4007:0']
    assert panel.level_combo.currentText() == '自动（初级战场）' and panel.points_combo.currentText() == '自动（累计25000）'
    panel.points_combo.setCurrentIndex(panel.points_combo.findData(10000))
    assert list(panel.catalog) == ['3001:0', '3002:0', '4004:0', '4006:0', '4006:1']
    panel.level_combo.setCurrentIndex(panel.level_combo.findData(4))
    assert list(panel.catalog) == ['3001:0', '3002:0', '3002:1', '4005:0']
    assert panel.table.rowCount() == 4
    # 选择与目录持久化；重开面板直接恢复
    saved = store.snapshot()['auction']['theater']
    assert saved['plan']['level'] == 4 and saved['plan']['points'] == 10000 and list(saved['catalog']) == list(panel.catalog)
    again = AuctionPanel(store, kind='theater')
    assert list(again.catalog) == list(panel.catalog) and again.level_combo.currentData() == 4
    assert theater_catalog({**saved['plan'], 'points': 0}) == {'3001:0': {'name': '拍品3001', 'price': '4001'},
                                                               '3002:0': {'name': '拍品3002', 'price': '4002'},
                                                               '3002:1': {'name': '拍品3002', 'price': '4002'}}
    panel.deleteLater(); again.deleteLater(); app.processEvents()


def test_theater_catalog_selection_reserves_before_listing(tmp_path):
    app = QApplication.instance() or QApplication([])
    panel = AuctionPanel(PluginConfigStore(tmp_path / 'config.json'), kind='theater')
    panel.show_status(dict(visible=False, now=0, rows=[], plan=PLAN))
    sent = []
    panel.requested.connect(lambda op, args: sent.append((op, args)))
    panel.checked = {'4006:1'}
    panel._start()
    assert sent == [('arm', {'keys': [dict(key='4006:1', name='拍品4006', price='5006')]})]
    panel.deleteLater(); app.processEvents()
