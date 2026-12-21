"""本阴司血月战绩与 CSV 导出。"""
from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QTableWidget, QVBoxLayout, QWidget)

COLUMNS = [('rank', '积分排名'), ('id', '玩家ID'), ('name', '名字'), ('sName', '服务器'),
           ('killRoleNum', '杀敌次数'), ('killGuardNum', '攻城次数'), ('score', '总积分'), ('dieNum', '死亡次数'),
           ('attendance', '出勤')]


def today_roster(snapshot, legion_id, account):
    """仅使用本阴司当天的完整 UI 快照，排除探测名单和历史预览。"""
    if not snapshot or not snapshot.get('own') or str(snapshot.get('id')) != str(legion_id):
        return None
    members = snapshot.get('members')
    if not isinstance(members, list) or not members:
        return None
    try:
        if datetime.fromisoformat(snapshot['saved_at']).date() != datetime.now().date():
            return None
        if int(snapshot.get('memberNum', len(members))) != len(members):
            return None
        ids = {str(m['id']) for m in members}
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    if len(ids) != len(members) or any(not i.isascii() or not i.isdecimal() or i.startswith('0') for i in ids):
        return None
    parts = str(account).split(':')
    if len(parts) >= 2 and parts[-2].isdigit():
        if parts[-1] != str(legion_id) or parts[-2] not in ids:
            return None
    if snapshot.get('roster_platform') and len(parts) >= 3 and parts[0] != snapshot['roster_platform']:
        return None
    return snapshot


def compare_attendance(data, roster):
    """按玩家 ID 合并展示，原始战绩始终单独缓存。"""
    if not roster:
        return data
    current = {str(m['id']): m for m in roster['members']}
    seen = {str(r['id']) for r in data['rows']}
    rows = [dict(r, attendance='出勤' if str(r['id']) in current else '参战 · 非现成员')
            for r in data['rows']]
    for pid, member in current.items():
        if pid not in seen:
            rows.append(dict(id=pid, name=member.get('name'), sName=member.get('sName'), attendance='缺席'))
    return dict(data, rows=rows, roster_at=roster['saved_at'], present=len(seen & current.keys()),
                absent=len(current.keys() - seen), former=len(seen - current.keys()))


def ranked_rows(rows):
    ordered = sorted(rows, key=lambda r: (r.get('attendance') == '缺席', r.get('score') is None,
                                         -(r.get('score') or 0), int(r['id'])))
    return [dict(row, rank=i+1 if row.get('score') is not None else None) for i, row in enumerate(ordered)]


def export_statistics(path, data):
    # BOM lets Excel open Chinese CSV without choosing an encoding.
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
            return "'" + value
        return '' if value is None else value
    with open(path, 'w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        columns = COLUMNS[:3] + COLUMNS[-1:] + COLUMNS[3:-1]
        writer.writerow(['战场ID', '战场名称', '阴司ID', '查询时间'] + [label for _, label in columns])
        for row in ranked_rows(data['rows']):
            writer.writerow([safe(data.get(k)) for k in ('warId', 'name', 'legionId', 'fetchedAt')]
                            + [safe(row.get(k)) for k, _ in columns])


class LegionBloodmoonPanel(QWidget):
    requested = Signal(str, dict)

    def __init__(self, cache_path=None, roster_lookup=None):
        super().__init__()
        self.data = None
        self.raw_data = None
        self.roster_lookup = roster_lookup
        self.cache_path = Path(cache_path) if cache_path else None
        self.cache = {'accounts': {}, 'selected': None}
        self.account = None
        if self.cache_path:
            try:
                saved = json.loads(self.cache_path.read_text(encoding='utf-8'))
                if isinstance(saved, dict) and isinstance(saved.get('accounts'), dict):
                    self.cache = saved
            except (OSError, ValueError):
                pass
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.history = QPushButton('刷新血月战场列表')
        self.selector = QComboBox()
        self.selector.setMinimumWidth(280)
        self.fetch = QPushButton('查看统计')
        self.refresh = QPushButton('重新读取本场')
        self.refresh.setEnabled(False)
        self.export = QPushButton('导出 CSV')
        self.export.setEnabled(False)
        self.fetch.setEnabled(False)
        top.addWidget(self.history)
        top.addWidget(self.selector, 1)
        top.addWidget(self.fetch)
        top.addWidget(self.refresh)
        top.addWidget(self.export)
        layout.addLayout(top)
        self.summary = QLabel('选择某次血月战场，查看该场本阴司成员战绩。')
        self.message = QLabel('按总积分降序排名；死亡次数使用游戏服务端统计。')
        for label in (self.summary, self.message):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([title for _, title in COLUMNS])
        self.table.horizontalHeader().moveSection(len(COLUMNS)-1, 3)
        self.table.setColumnWidth(len(COLUMNS)-1, 145)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.history.clicked.connect(lambda: self.requested.emit('history', {'open_view':True}))
        self.fetch.clicked.connect(self.request_statistics)
        self.selector.currentIndexChanged.connect(self.select_war)
        self.refresh.clicked.connect(lambda: self.request_statistics(force=True))
        self.export.clicked.connect(self.export_csv)
        selected = self.cache.get('selected')
        if selected in self.cache['accounts']:
            try:
                self.account = selected
                self.populate()
            except (KeyError, TypeError, ValueError):
                self.account = None
                self.selector.clear()
                self.clear()

    def save_cache(self):
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.cache_path.parent, prefix=self.cache_path.name, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(self.cache, stream, ensure_ascii=False, allow_nan=False)
            os.replace(temporary, self.cache_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def populate(self):
        previous = self.selector.currentData() or {}
        bucket = self.cache['accounts'][self.account]
        self.selector.blockSignals(True)
        self.selector.clear()
        for war in bucket['wars'].values():
            cached = str(war['warId']) in bucket['results']
            self.selector.addItem(f"S{war.get('seasonId', 0)} · {war['name']} · {war['warId']}" + ('（已缓存）' if cached else ''), war)
        index = next((i for i in range(self.selector.count())
                      if self.selector.itemData(i)['warId'] == previous.get('warId')), 0)
        self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
        self.select_war()
        self.busy(False)

    def select_war(self, *_):
        self.clear()
        war = self.selector.currentData()
        bucket = self.cache['accounts'].get(self.account, {})
        cached = bucket.get('results', {}).get(str(war['warId'])) if war else None
        if cached:
            self.accept(cached, save=False)
            if self.isVisible():
                self.ensure_roster()
        else:
            self.message.setText('本场尚无缓存，点击查看统计首次拉取。')

    def clear(self, *_):
        self.data = None
        self.raw_data = None
        self.table.setRowCount(0)
        self.export.setEnabled(False)
        self.summary.setText('选择的战场已变更，请拉取成员统计。')

    def busy(self, value):
        self.history.setEnabled(not value)
        self.selector.setEnabled(not value)
        self.fetch.setEnabled(not value and self.selector.count() > 0)
        self.refresh.setEnabled(not value and self.selector.count() > 0)
        self.export.setEnabled(not value and self.data is not None)

    def accept_history(self, data):
        self.account = data.get('account', 'unknown')
        bucket = self.cache['accounts'].setdefault(self.account, {'wars': {}, 'results': {}})
        for war in data['rows']:
            bucket['wars'][str(war['warId'])] = war
        self.cache['selected'] = self.account
        self.save_cache()
        self.populate()

    def request_statistics(self, _checked=False, *, force=False):
        war = self.selector.currentData()
        if war:
            cached = self.cache['accounts'].get(self.account, {}).get('results', {}).get(str(war['warId']))
            if cached and not force:
                self.accept(cached, save=False)
                self.ensure_roster()
                return
            self.requested.emit('statistics', dict(war, cacheAccount=self.account, open_view=force))

    def showEvent(self, event):
        super().showEvent(event)
        self.ensure_roster()

    def roster(self):
        if self.raw_data is None or not self.roster_lookup:
            return None
        lid = str(self.raw_data['legionId'])
        return today_roster(self.roster_lookup(lid), lid, self.account)

    def refresh_attendance(self):
        if self.raw_data is not None:
            self.accept(self.raw_data, save=False)

    def ensure_roster(self):
        if self.raw_data is None or not self.roster_lookup:
            return
        roster = self.roster()
        if self.data.get('roster_at') != (roster or {}).get('saved_at'):
            self.refresh_attendance()
        if not roster and self.fetch.isEnabled():
            self.requested.emit('roster', dict(cacheAccount=self.account, warId=self.raw_data['warId']))

    def accept(self, data, *, save=True):
        war = self.selector.currentData()
        if not war or war['warId'] != data['warId']:
            return
        if data.get('cacheAccount', self.account) != self.account:
            return
        from .legion import NumericItem
        self.raw_data = data
        self.data = compare_attendance(data, self.roster())
        rows = ranked_rows(self.data['rows'])
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, (key, _) in enumerate(COLUMNS):
                value = row.get(key)
                item = NumericItem('—' if value is None else str(value))
                item.setData(Qt.ItemDataRole.UserRole, value)
                if row.get('attendance') == '缺席':
                    item.setForeground(QColor('#dc5151'))
                    item.setToolTip('当前阴司成员，本场战绩名单中没有该玩家 ID')
                self.table.setItem(i, j, item)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        summary = f"{data['name']} · 战场 {data['warId']} · 阴司 {data['legionId']} · 战绩成员 {len(data['rows'])} 人"
        if 'roster_at' in self.data:
            result = self.data
            summary += (f"\n现有成员 {result['present'] + result['absent']} 人 · 出勤 {result['present']} 人"
                        f" · 缺席 {result['absent']} 人 · 参战但非现成员 {result['former']} 人"
                        f"\n名单时间：{result['roster_at']}　战绩时间：{data['fetchedAt']}")
        else:
            summary += f"\n战绩时间：{data['fetchedAt']} · 当天成员名单未核实，暂不判定缺席"
        self.summary.setText(summary)
        self.message.setText(('已显示本地缓存，需要更新请点击“重新读取本场”。\n' if not save else '查询结果已缓存。\n') + data['note'])
        self.export.setEnabled(True)
        if save and self.account:
            self.cache['accounts'][self.account]['results'][str(data['warId'])] = data
            try:
                self.save_cache()
            except (OSError, ValueError) as exc:
                self.message.setText(f'统计已显示，但缓存保存失败：{exc}')

    def export_csv(self):
        if self.data is None:
            return
        if self.data.get('roster_at') and not self.roster():
            self.ensure_roster()
            return
        path, _ = QFileDialog.getSaveFileName(self, '导出血月统计',
            f"血月统计_{datetime.now():%Y%m%d_%H%M%S}.csv", 'CSV 文件 (*.csv)')
        if not path:
            return
        if not path.lower().endswith('.csv'):
            path += '.csv'
        try:
            export_statistics(path, self.data)
            self.message.setText(f'已导出：{path}')
        except (OSError, ValueError) as exc:
            self.message.setText(f'导出失败：{exc}')
