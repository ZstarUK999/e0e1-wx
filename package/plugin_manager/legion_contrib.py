"""阴司透视 · 每日贡献：按天保存本阴司成员的贡献，隔天相减得到每人每天的数值。

游戏只给「今日贡献」和「总贡献」，不给历史。总贡献 − 今日贡献 = 当天 0 点时的总贡献（下称基数），
当天任何时候读都是同一个数；所以相邻两天的基数相减，就是前一天的完整贡献。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QVBoxLayout, QWidget)

LOG = logging.getLogger('plugin_manager')
BEIJING = timezone(timedelta(hours=8))
KEEP_DAYS = 35
WINDOW_DAYS = 7


def game_today() -> str:
    """游戏日：北京时间 0 点换天。"""
    return datetime.now(BEIJING).date().isoformat()


def shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _number(value):
    return value if type(value) in (int, float) and value >= 0 else None


def _last_day(member):
    """成员最后在线的游戏日；在线或没有时间时返回 None。"""
    stamp = _number(member.get('lastOnlineTime'))
    if member.get('isOnline') is not False or not stamp:
        return None
    try:
        return datetime.fromtimestamp(stamp / 1000 if stamp > 1e12 else stamp, BEIJING).date().isoformat()
    except (ValueError, OSError, OverflowError):
        return None


class ContribStore:
    """{阴司ID: {游戏日: {玩家ID: {name, base, today}}}}；base 是当天 0 点的总贡献。"""

    def __init__(self, path):
        self.path = Path(path)
        self.legions = {}
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            for lid, days in data.items():
                self.legions[lid] = {date.fromisoformat(day).isoformat():
                                     {pid: dict(name=str(row['name']), base=row['base'], today=row['today'])
                                      for pid, row in members.items()} for day, members in days.items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.legions = {}
            LOG.warning('每日贡献记录读取失败，按空记录处理：%s', exc)
            try:
                # 历史补不回来：坏文件留底，不让下一次保存直接盖掉。
                os.replace(self.path, self.path.with_name(self.path.name + '.bad'))
            except OSError:
                pass

    def days(self, lid) -> dict:
        return self.legions.get(str(lid), {})

    def record(self, data, *, day=None) -> int:
        """记下一次本阴司成员读取，返回记到的人数。同一天可重复调用。"""
        lid, day = str(data['id']), day or data.get('serverDay') or game_today()
        saved = self.days(lid).get(day, {})
        members = dict(saved)
        for row in data.get('members') or []:
            total, today = _number(row.get('contrib')), _number(row.get('contribDay'))
            if total is None or today is None or today > total:
                continue
            last = _last_day(row)
            if last and last < day:
                # 今天没上过线：今日贡献可能还是上次在线那天留下的，不能从总贡献里扣掉。
                today = 0
            pid = str(row['id'])
            base = total - today
            old = saved.get(pid)
            if old and old['base'] > base:
                # 跨天后界面缓存没刷新时，扣掉的是昨天的贡献，基数会偏小；同一天取大的。
                base, today = old['base'], max(0, total - old['base'])
            members[pid] = dict(name=str(row.get('name') or ''), base=base, today=today)
        if members == saved:
            return len(members)
        days = {**self.days(lid), day: members}
        oldest = shift(max(days), -KEEP_DAYS)
        legions = {**self.legions, lid: {key: days[key] for key in sorted(days) if key > oldest}}
        self._save(legions)
        self.legions = legions
        return len(members)

    def _save(self, legions):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(legions, stream, ensure_ascii=False, allow_nan=False)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def daily(self, lid, pid, day):
        """某人某天的贡献：(数值或 None, 是否为全天结算值, 说明)。"""
        days, pid = self.days(lid), str(pid)
        known = [key for key in sorted(days) if pid in days[key]]
        row = days[day][pid] if day in known else None
        start = max((key for key in known if key <= day), default=None)
        end = min((key for key in known if key > day), default=None)
        if start is None:
            return None, False, '这天之前没有记录'
        if end is None:
            return (row['today'], False, '当天最后一次读取时的数值，次日读取后结算') if row else (None, False, '这天没有记录')
        total = days[end][pid]['base'] - days[start][pid]['base']
        if total < 0:
            return None, False, '总贡献变小（可能退出后重新加入），无法计算'
        if total == 0 and not (row and row['today']):
            return 0, True, ''
        if row and end == shift(day, 1):
            return max(total, row['today']), True, ''
        note = f'中间有几天没记录：{start[5:]} 至 {shift(end, -1)[5:]} 合计 {total}'
        return (row['today'] if row else None), False, note

    def total(self, lid, pid, first, last):
        """first 至 last 的合计：(数值或 None, 实际起始日)。中间漏记的天也算在内。"""
        days, pid = self.days(lid), str(pid)
        known = [key for key in sorted(days) if first <= key <= last and pid in days[key]]
        if not known:
            return None, None
        end = days[known[-1]][pid]
        value = end['base'] + end['today'] - days[known[0]][pid]['base']
        return (value if value >= 0 else None), known[0]


class LegionContribPanel(QWidget):
    """每日贡献页签：成员 × 近 7 天。"""

    def __init__(self, store: ContribStore):
        super().__init__()
        self.store, self.legion_id, self.day = store, None, None
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.message = QLabel()
        self.message.setWordWrap(True)
        top.addWidget(self.message, 1)
        self.export = QPushButton('导出每日贡献 CSV')
        self.export.clicked.connect(self.export_csv)
        top.addWidget(self.export)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.show_legion(None)

    def showEvent(self, event):
        super().showEvent(event)
        if self.day != game_today():
            self.show_legion(self.legion_id)

    def show_legion(self, lid):
        from .legion import NumericItem
        self.legion_id, self.day = lid, game_today()
        window = [shift(self.day, offset) for offset in range(1 - WINDOW_DAYS, 1)]
        days = self.store.days(lid)
        members = days[max(days)] if days else {}
        headers = ['名字', '玩家ID', *(day[5:] for day in window[:-1]), window[-1][5:] + '（今天）', f'近{WINDOW_DAYS}天合计']
        self.table.setSortingEnabled(False)
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(members))
        for i, (pid, member) in enumerate(members.items()):
            total, since = self.store.total(lid, pid, window[0], window[-1])
            cells = [(member['name'] or '—', None, ''), (pid, None, '')]
            for day in window:
                value, final, note = self.store.daily(lid, pid, day)
                text = '—' if value is None else f'{value:g}' if final or day == self.day else f'{value:g}*'
                cells.append((text, -1 if value is None else value, note))
            cells.append(('—' if total is None else f'{total:g}', -1 if total is None else total,
                          f'从 {since[5:]} 开始有记录' if since and since > window[0] else ''))
            for j, (text, number, note) in enumerate(cells):
                item = NumericItem(text)
                if number is not None:
                    item.setData(Qt.ItemDataRole.UserRole, number)
                item.setToolTip(note)
                self.table.setItem(i, j, item)
        self.table.setSortingEnabled(True)
        self.table.sortItems(len(headers) - 1, Qt.SortOrder.DescendingOrder)
        self.export.setEnabled(bool(members))
        self.message.setText(
            f'已记录 {len(days)} 天，最近一次 {max(days)}。带 * 的是当天最后一次读取时的数，还没结算或中间漏记，鼠标停留看说明'
            if days else '还没有记录。开启「阴司日常」后每天自动记一次，点「打开本阴司并读取」也会记；第二天起能看到前一天的完整贡献')

    def export_csv(self):
        from .legion import csv_text, save_csv
        path, _ = QFileDialog.getSaveFileName(self, '导出每日贡献', f'阴司每日贡献_{self.legion_id}_{self.day}.csv',
                                              'CSV 文件 (*.csv)')
        if not path:
            return
        columns = range(self.table.columnCount())
        rows = [[self.table.horizontalHeaderItem(j).text() for j in columns]]
        rows += [[csv_text(self.table.item(i, j).text()) for j in columns] for i in range(self.table.rowCount())]
        path, error = save_csv(path, rows)
        self.message.setText(f'导出失败：{error}' if error else f'已导出 {len(rows) - 1} 位成员：{path}')
