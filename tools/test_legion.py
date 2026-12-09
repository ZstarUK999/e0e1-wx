import csv
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from types import SimpleNamespace
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog
from package.plugin_manager.legion import COLUMNS, LegionHistory, LegionPanel

def test_history_and_selector(tmp_path):
    app=QApplication.instance() or QApplication([])
    panel=LegionPanel(SimpleNamespace(path=tmp_path/'plugins.json'))
    row={'id':'123','name':'测试阴司','members':[{'id':'99','name':'甲','fightPower':9},{'id':'98','name':'乙','fightPower':100}]}
    panel.accept(row)
    assert panel.selector.count()==1 and panel.table.rowCount()==2
    assert panel.table.item(0,0).text()=='98'
    assert LegionHistory(tmp_path/'legion_history.json').rows['123']['name']=='测试阴司'
    selected=[];panel.requested.connect(selected.append)
    panel._request();assert selected==['123']
    panel.selector.setEditText('456');panel._request();assert selected[-1]=='456'
    panel.selector.setEditText('-1');panel._request();assert len(selected)==2
    again=LegionPanel(SimpleNamespace(path=tmp_path/'plugins.json'))
    assert again.selected=='123' and again.table.rowCount()==2
    panel.close();again.close()

def test_corrupt_history(tmp_path):
    path=tmp_path/'history.json';path.write_text('bad',encoding='utf-8')
    assert LegionHistory(path).rows=={}


def test_export_keeps_departed_members_visible_and_excludes_them_from_csv(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    panel=LegionPanel(SimpleNamespace(path=tmp_path/'plugins.json'))
    db=panel.scan.db
    db.import_bloodmoon([{'id':'42','name':'原阴司','members':[{'id':12000100},{'id':12000101}]}])
    db.record(12000100,dict(id=12000100,legionId='77',name='已转阴司'))
    panel.accept(dict(id='42',name='原阴司',members=[]),searched=True)
    status=next(i for i,(key,_) in enumerate(COLUMNS) if key=='membershipStatus')
    assert panel.table.rowCount()==2
    assert {panel.table.item(row,status).text() for row in range(2)}=={'已离开','待确认'}
    target=tmp_path/'members.csv'
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *args:(str(target),'CSV'))
    panel.export_members.click()
    with target.open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    assert [(row['玩家ID'],row['归属状态']) for row in rows]==[('12000101','待确认')]
    assert '已导出 1 位成员' in panel.message.text()
    panel.close()


def test_members_export_uses_sorted_snapshot_and_peak_power_in_ten_thousands(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = SimpleNamespace(path=tmp_path / 'plugins.json')
    panel = LegionPanel(store)
    assert not panel.export_members.isEnabled()
    panel.accept({'id': '42', 'members': [
        {'id': '1', 'name': '甲', 'fightPower': 9, 'maxFightPower': 12, 'personalInfluence': 0},
        {'id': '2', 'name': '=乙,成员', 'fightPower': 100_000_000, 'maxFightPower': '123456789', 'personalInfluence': 17_760_000},
        {'id': '3', 'name': '丙', 'fightPower': 100_000, 'seasonModulePower': 40_000_000},
    ]})
    panel.close()

    cached = LegionPanel(store)
    assert cached.export_members.isEnabled()
    influence_column = next(i for i, (key, _) in enumerate(COLUMNS) if key == 'personalInfluence')
    assert cached.table.horizontalHeaderItem(influence_column).text() == '个人势力值（万）'
    cached.table.sortItems(influence_column, Qt.SortOrder.DescendingOrder)
    assert [cached.table.item(row, influence_column).text() for row in range(3)] == ['1776', '0', '—']
    peak_column = next(i for i, (key, _) in enumerate(COLUMNS) if key == 'maxFightPower')
    assert cached.table.horizontalHeaderItem(peak_column).text() == '历史最高战力（万）'
    cached.table.sortItems(peak_column, Qt.SortOrder.DescendingOrder)
    assert [cached.table.item(row, peak_column).text() for row in range(3)] == ['12345.6789', '0.0012', '—']

    target = tmp_path / '阴司成员'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(target), 'CSV'))
    cached.export_members.click()
    path = target.with_suffix('.csv')
    assert path.read_bytes().startswith(b'\xef\xbb\xbf')
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    assert [row['玩家ID'] for row in rows] == ['2', '1', '3']
    assert [row['历史最高战力（万）'] for row in rows] == ['12345.6789', '0.0012', '']
    assert [row['个人势力值（万）'] for row in rows] == ['1776', '0', '']
    assert rows[0]['名字'] == "'=乙,成员"
    assert [row['战力（万）'] for row in rows] == ['10000', '0.0009', '10']
    assert '已导出 3 位成员' in cached.message.text()

    blocked_path = tmp_path / '目录.csv'
    blocked_path.mkdir()
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(blocked_path), 'CSV'))
    cached.export_members.click()
    assert cached.message.text().startswith('导出失败：')
    assert blocked_path.is_dir()

    cached.accept({'id': '42', 'members': []})
    assert not cached.export_members.isEnabled()
    cached.close()
