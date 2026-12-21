"""阴司透视 · 砍一刀盘点：对照本阴司成员名单和今天的砍价记录，列出谁还没砍。

只负责整理与显示。数据只来自被动钩子截获的回包（legion_runtime.js 的 readLegionBargain）：
玩家在游戏里打开砍一刀页时游戏自己发请求，钩子复制回包，插件自动重读。插件不发请求、不读游戏模型。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
                               QVBoxLayout, QWidget)

from .legion import JOBS, NumericItem
from .power_format import format_power

COLUMNS = ['状态', '名字', '玩家ID', '职位', '战力', '在线状态', '最后在线', '加入时间', '砍掉金额']
NOT_YET, DONE, GONE = '未砍', '已砍', '已砍（不在名单）'
ORDER = {NOT_YET: 0, DONE: 1, GONE: 2}


def _stamp(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return None
    return value / 1000 if value > 1e12 else value


def _time_text(value):
    stamp = _stamp(value)
    if stamp is None:
        return '—'
    try:
        return datetime.fromtimestamp(stamp).strftime('%m-%d %H:%M')
    except (ValueError, OSError, OverflowError):
        return str(value)


def tally(data, members):
    """把砍价记录对到成员名单上：返回 (行列表, 统计)。未砍在前，同状态按战力降序。"""
    records = {str(r.get('roleId')): r for r in data.get('records') or [] if str(r.get('roleId') or '')}
    day_start = _stamp(data.get('dayStart'))
    rows = []
    seen = set()
    for member in members:
        pid = str(member.get('id'))
        seen.add(pid)
        record = records.get(pid)
        joined = _stamp(member.get('joinTime'))
        rows.append(dict(member, id=pid, status=DONE if record else NOT_YET,
                         amount=record.get('amount') if record else None,
                         joinedToday=bool(day_start and joined and joined >= day_start)))
    for pid, record in records.items():
        if pid not in seen:
            rows.append(dict(id=pid, name=record.get('name') or '', status=GONE, amount=record.get('amount')))

    def power(row):
        try:
            return float(row.get('fightPower') or 0)
        except (TypeError, ValueError):
            return 0.0
    rows.sort(key=lambda row: (ORDER[row['status']], -power(row)))
    missing = [row for row in rows if row['status'] == NOT_YET]
    stats = dict(members=len(members), bargained=len(records), done=len(members) - len(missing),
                 missing=len(missing), joinedToday=sum(1 for row in missing if row.get('joinedToday')),
                 amount=sum(r.get('amount') or 0 for r in records.values()))
    return rows, stats


class LegionBargainPanel(QWidget):
    """砍一刀盘点页签：一张表 + 读取 / 复制未砍名单。"""
    requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.summary = QLabel('在游戏里打开阴司的砍一刀页，这里会自动盘点谁还没砍')
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        top.addWidget(self.summary, 1)
        self.refresh = QPushButton('重读已截获数据')
        self.refresh.setToolTip('重新整理钩子已截获的砍一刀回包；不发请求、不打开页面。要最新数据请在游戏里重新打开砍一刀页')
        self.refresh.clicked.connect(self.requested.emit)
        top.addWidget(self.refresh)
        self.copy = QPushButton('复制未砍名单')
        self.copy.setEnabled(False)
        self.copy.clicked.connect(self.copy_missing)
        top.addWidget(self.copy)
        self.message = QLabel('数据来自钩子截获的回包：砍价记录取自砍一刀页，成员名单取自阴司大厅，没有时用阴司成员页的本地快照')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.rows = []
        self.data = None

    def accept(self, data, members, *, roster_note=''):
        """data 为 readLegionBargain 的结果；members 为已定好的成员名单（可能来自本地快照）。"""
        self.data = data
        if not data.get('ready'):
            self.rows = []
            self.table.setRowCount(0)
            self.copy.setEnabled(False)
            self.summary.setText(data.get('reason') or '砍一刀数据未就绪')
            return
        rows, stats = tally(data, members)
        self.rows = rows
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            status = row['status'] + ('（今日入司）' if row.get('joinedToday') else '')
            online = row.get('isOnline')
            cells = [status, row.get('name') or '—', row['id'], JOBS.get(row.get('job'), '—') if 'job' in row else '—',
                     format_power(row.get('fightPower')) if row.get('fightPower') is not None else '—',
                     ('在线' if online else '离线') if isinstance(online, bool) else '—',
                     _time_text(row.get('lastOnlineTime')), _time_text(row.get('joinTime')),
                     '—' if row.get('amount') is None else str(row['amount'])]
            for j, text in enumerate(cells):
                item = NumericItem(text)
                if j == 0:
                    item.setData(Qt.ItemDataRole.UserRole, ORDER[row['status']])
                elif j == 4:
                    try:
                        item.setData(Qt.ItemDataRole.UserRole, float(row.get('fightPower')))
                    except (TypeError, ValueError):
                        item.setData(Qt.ItemDataRole.UserRole, -1)
                if row['status'] == NOT_YET:
                    item.setForeground(Qt.GlobalColor.red)
                self.table.setItem(i, j, item)
        self.table.setSortingEnabled(True)
        # 打开排序会按表头上次的排序列重排；固定按状态升序（稳定排序，同状态保持战力降序）。
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.copy.setEnabled(stats['missing'] > 0)
        price = data.get('price')
        mine = '我已买' if data.get('purchased') else ('我已砍' if data.get('bargained') else '我还没砍')
        if not members:
            head = f"今日已砍 {stats['bargained']} 人（没有本阴司成员名单，无法列出未砍的人：先在游戏里打开阴司大厅，再打开砍一刀页）"
        else:
            head = (f"成员 {stats['members']} 人 · 已砍 {stats['done']} · 未砍 {stats['missing']}"
                    + (f"（其中今日入司 {stats['joinedToday']}）" if stats['joinedToday'] else '')
                    + (f" · 名单外已砍 {stats['bargained'] - stats['done']}" if stats['bargained'] > stats['done'] else ''))
        self.summary.setText(f"{head}\n当前售价 {price}（累计砍掉 {stats['amount']}）· {mine}")
        stamp = _time_text(data.get('capturedAt'))
        self.message.setText(f'砍价记录截获于 {stamp} · {roster_note or "成员名单来自阴司大厅回包"}；'
                             '今日入司的人若是换阴司过来的，当天不能砍')

    def missing_names(self):
        return [row.get('name') or row['id'] for row in self.rows if row['status'] == NOT_YET]

    def copy_missing(self):
        names = self.missing_names()
        if not names:
            return
        QGuiApplication.clipboard().setText('、'.join(names))
        self.message.setText(f'已复制 {len(names)} 个未砍成员名字')
