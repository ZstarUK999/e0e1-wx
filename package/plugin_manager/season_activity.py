"""Historical Blood Moon activity assessments for the current legion."""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime
from statistics import mean
import time

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QSplitter, QStyle, QStyleOptionComboBox, QStyleOptionViewItem, QStyledItemDelegate,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .season_legion_statistics import (
    active_revive_count, complete_player_reports, complete_reports, guard_kills, load_reports,
)
from .power_format import format_power
from .season_affiliation import SETTLEMENT, battle_affiliation, remember_affiliations
from .season_activity_html import export_activity_html
from .store import ACTIVITY_AVERAGE_DROP_MAX

LOG = logging.getLogger('plugin_manager')
METRICS = (
    ('score', '积分'), ('pillCount', '爆丹次数'), ('killGuardNum', '刨地次数'),
    ('killRoleNum', '杀人次数'), ('activeMinutes', '活跃时长（分钟）'),
)
BREAKDOWN = (('dieNum', '死亡次数'), ('activeReviveCount', '重生次数'), ('guardKills', '守卫击杀'))
SETTLEMENT_KEYS = ('score', 'dieNum', 'killGuardNum', 'killRoleNum')
BACKGROUND_METRICS = ('pillCount', 'activeMinutes')
EDGE_PAGE_SIZE = 15
METRIC_HINTS = {
    'pillCount': '死亡次数 + 主动复活次数 − 6',
    'killGuardNum': '取本场结算的攻城次数',
    'activeMinutes': '最早一条到最晚一条战报的时间差，包含守卫战斗和中间间隔',
}
RATINGS = ('待定', '合格', '不合格')
RATING_COLORS = {'合格': '#e2f3e4', '不合格': '#fbe2e1'}
SUMMARY_IDENTITY_HEADERS = ('考核', '玩家', '当前战力', '战绩场次')
POWER_COLUMN = SUMMARY_IDENTITY_HEADERS.index('当前战力')


def activity_row(settlement, minutes, revives):
    deaths = settlement.get('dieNum')
    pills = deaths + revives - 6 if deaths is not None and revives is not None else None
    return dict(settlement, activeReviveCount=revives, pillCount=pills, activeMinutes=minutes)


def _settlement_row(settlement, previous):
    if previous is None:
        return activity_row(settlement, None, None)
    if any(settlement.get(key) != previous.get(key) for key in SETTLEMENT_KEYS):
        return dict(activity_row(settlement, None, None), activitySpanRead=False,
                    activityPending=['duration', 'revives'])
    return {**previous, **settlement}


def _activity_minutes(battles):
    try:
        times = [float(battle['time']) for battle in battles]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if times and all(math.isfinite(stamp) and stamp > 0 for stamp in times):
        return (max(times) - min(times)) / 60000
    return None


async def _load_edge_minutes(transport, args, current):
    first = await transport.season_insight('reports', dict(args, start=0, pageSize=EDGE_PAGE_SIZE))
    total = first.get('total')
    if type(total) is not int or total < 0 or len(first['rows']) != min(total, EDGE_PAGE_SIZE):
        raise RuntimeError('全部战报首页与总条数不一致')
    edges = list(first['rows'])
    if total > EDGE_PAGE_SIZE and current():
        start = (total - 1) // EDGE_PAGE_SIZE * EDGE_PAGE_SIZE
        last = await transport.season_insight('reports', dict(args, start=start, pageSize=EDGE_PAGE_SIZE))
        if last.get('total') != total or len(last['rows']) != total - start:
            raise RuntimeError('全部战报末页与总条数不一致')
        edges.extend(last['rows'])
    minutes = _activity_minutes(edges)
    if edges and minutes is None:
        raise RuntimeError('首页或末页缺少有效战斗时间')
    return minutes


async def _load_player_activity(feature, entry, settlement, account, session, generation, live, errors,
                                report_keys, pending_reports):
    def current():
        return feature.current(session, generation)

    war_id, role_id = entry['warId'], settlement['id']
    args = dict(warId=war_id, roleId=int(role_id))
    pending = set(settlement.get('activityPending', ()))
    cache = feature.panel.cache[account]['reports']

    def available(scope):
        if not live:
            return False
        if report_keys is None or f'{war_id}:{role_id}:{scope}' in report_keys:
            return True
        pending_reports.add((war_id, role_id))
        return False

    def report_error(label, exc):
        # Older clients and pages evicted after the history read can still miss.
        text = str(exc)
        if ('游戏里还没打开过该玩家的' in text and '战报' in text) or '游戏里只翻到了该玩家战报的前' in text:
            pending_reports.add((war_id, role_id))
        else:
            errors.append(f"{entry['name']} · {settlement.get('name') or role_id} 的{label}：{exc}")

    minutes = settlement.get('activeMinutes')
    span_read = minutes is not None or settlement.get('activitySpanRead', False)
    if not span_read and 'duration' not in pending:
        full = cache.get(f'{war_id}:{role_id}', {})
        if full.get('complete'):
            minutes = _activity_minutes(full['rows'])
            span_read = minutes is not None or not full['rows']
    if not span_read and current() and available('all'):
        try:
            minutes = await _load_edge_minutes(feature.transport, args, current)
            span_read = True
            pending.discard('duration')
        except Exception as exc:
            report_error('活跃时长', exc)

    revives = settlement.get('activeReviveCount')
    if span_read and minutes is None:
        revives = 0
        pending.discard('revives')
    if revives is None and current():
        reports = None
        if 'revives' not in pending:
            reports = complete_player_reports(cache, war_id, role_id)
        if reports is None and available('players'):
            try:
                reports = await load_reports(feature, dict(args, reportFilter='players'),
                                             session, generation, account, force='revives' in pending)
            except Exception as exc:
                report_error('玩家战报', exc)
        if reports is not None:
            revives = active_revive_count(reports['rows'], role_id)
            pending.discard('revives')
    kills = settlement.get('guardKills')
    guards = complete_reports(cache, war_id, role_id, 'guards')
    if guards is None and current() and available('guards'):
        try:
            guards = await load_reports(feature, dict(args, reportFilter='guards'), session, generation, account)
        except Exception as exc:
            report_error('守卫战报', exc)
    if guards is not None:
        kills = guard_kills(guards['rows'], role_id)
    row = dict(activity_row(settlement, minutes, revives), guardKills=kills)
    return dict(row, activitySpanRead=span_read, activityPending=sorted(pending))


def _item(value):
    item = QTableWidgetItem()
    item.setData(Qt.ItemDataRole.DisplayRole, '—' if value is None else
                 round(value, 2) if isinstance(value, float) else value)
    return item


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    return table


class _RatingDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == POWER_COLUMN:
            option.text = format_power(index.data(Qt.ItemDataRole.DisplayRole))

    def paint(self, painter, option, index):
        style = QStyleOptionViewItem(option)
        self.initStyleOption(style, index)
        if style.backgroundBrush.style() == Qt.BrushStyle.NoBrush:
            super().paint(painter, option, index)
            return
        painter.save()
        painter.fillRect(style.rect, style.backgroundBrush)
        painter.setPen(style.palette.text().color())
        painter.setFont(style.font)
        text_rect = style.rect.adjusted(7, 0, -7, 0)
        text = style.fontMetrics.elidedText(style.text, style.textElideMode, max(0, text_rect.width()))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        painter.restore()


class _RatingCombo(QComboBox):
    def set_rating_style(self, rating):
        color = RATING_COLORS.get(rating)
        colors = f'background-color: {color}; color: #202020;' if color else ''
        self.setStyleSheet(f'''
            QComboBox {{ padding: 1px 26px 1px 8px; {colors} }}
            QComboBox::drop-down {{ subcontrol-origin: border; subcontrol-position: top right; width: 24px; }}
            QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
        ''')

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                            QStyle.SubControl.SC_ComboBoxArrow, self).center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(option.palette.text().color(), 1.5))
        x, y = arrow.x(), arrow.y()
        painter.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])
        painter.end()


class SeasonActivityPanel(QWidget):
    requested = Signal(str, dict)

    def __init__(self, insight, *, defer_hidden=False):
        super().__init__()
        self._defer_hidden = defer_hidden
        self._summary_pending = False
        self.insight = insight
        self.bucket = {}
        self.players = {}
        self.selected_player = None
        self.ready = self.loading = False
        layout = QVBoxLayout(self)
        title = QLabel('血月积极度考核')
        title.setObjectName('panelTitle')
        layout.addWidget(title)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.refresh = QPushButton('打开血月并读取本阴司战绩')
        self.refresh.setToolTip('打开血月主界面，汇总游戏已加载的战绩和战报，不自动逐人翻页。')
        self.refresh.clicked.connect(lambda: self.requested.emit('activity', {'open_view': True}))
        controls.addWidget(self.refresh)
        self.stop = QPushButton('停止读取')
        self.stop.clicked.connect(lambda: self.requested.emit('stop_activity', {}))
        controls.addWidget(self.stop)
        self.export_web = QPushButton('导出网页')
        self.export_web.clicked.connect(self.export_html)
        controls.addWidget(self.export_web)
        controls.addStretch()
        self.modes = QButtonGroup(self)
        self.mode = mean
        for label, mode in (('平均', mean), ('最高', max), ('最低', min)):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(mode is self.mode)
            self.modes.addButton(button)
            button.clicked.connect(lambda checked, mode=mode: self._set_mode(mode) if checked else None)
            controls.addWidget(button)
        settings = insight.store.snapshot()['ui']
        self.average_drop = settings['activity_average_drop']
        self.average_drop_input = QSpinBox()
        self.average_drop_input.setRange(0, ACTIVITY_AVERAGE_DROP_MAX)
        self.average_drop_input.setKeyboardTracking(False)
        self.average_drop_input.setSuffix(' 场')
        self.average_drop_input.setValue(self.average_drop)
        self.average_drop_input.setToolTip('平均视图中，每位玩家的各项指标分别剔除最低的有效场次。')
        label = QLabel('剔除最低')
        label.setBuddy(self.average_drop_input)
        controls.addWidget(label)
        controls.addWidget(self.average_drop_input)
        self.average_drop_input.valueChanged.connect(self._set_average_drop)
        self.include_former_members = settings['activity_include_former_members']
        self.include_former = QCheckBox('包含当前不在阴司的玩家')
        self.include_former.setChecked(self.include_former_members)
        self.include_former.setToolTip('纳入本阴司历史结算中有战绩的玩家，补齐缺失明细时可重新拉取。')
        self.include_former.toggled.connect(self._set_include_former_members)
        layout.addWidget(self.include_former)
        self.message = QLabel('连接游戏后拉取本阴司各场血月结算与战报。')
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.summary = _table([*SUMMARY_IDENTITY_HEADERS, *(label for _, label in METRICS)])
        self.summary.setItemDelegate(_RatingDelegate(self.summary))
        self.summary.horizontalHeaderItem(POWER_COLUMN).setToolTip('上次刷新本阴司当前成员时读取的战力')
        row_height = max(34, self.summary.fontMetrics().height() + 16)
        row_header = self.summary.verticalHeader()
        row_header.setMinimumSectionSize(row_height)
        row_header.setDefaultSectionSize(row_height)
        self.summary.sortItems(len(SUMMARY_IDENTITY_HEADERS), Qt.SortOrder.DescendingOrder)
        self.summary.cellClicked.connect(self._select_player)
        self.summary.currentCellChanged.connect(lambda row, col, *_: self._select_player(row, col))
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.detail_title = QLabel()
        self.detail_title.setTextFormat(Qt.TextFormat.PlainText)
        detail_layout.addWidget(self.detail_title)
        self.details = _table(['赛季', '战场', '战场ID'] + [label for _, label in METRICS + BREAKDOWN]
                              + ['本场阴司', '当时名字'])
        for index, (key, _) in enumerate(METRICS):
            if key in METRIC_HINTS:
                self.summary.horizontalHeaderItem(index + len(SUMMARY_IDENTITY_HEADERS)).setToolTip(METRIC_HINTS[key])
                self.details.horizontalHeaderItem(index + 3).setToolTip(METRIC_HINTS[key])
        detail_layout.addWidget(self.details, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.summary)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 1)
        self.set_ready(False)
        cached = max((value for value in insight.cache.values() if 'activity_wars' in value),
                     key=lambda value: value.get('activity_updated_at', 0), default={})
        self.show_bucket(cached)
        if cached.get('activity_wars'):
            self._show_cached_scope()

    def set_ready(self, ready):
        self.ready = ready
        self.refresh.setEnabled(self.ready and not self.loading)
        self.stop.setEnabled(self.ready and self.loading)

    def set_loading(self, loading):
        self.loading = loading
        self.set_ready(self.ready)

    def show_bucket(self, bucket):
        if self.bucket is not bucket:
            self.selected_player = None
        self.bucket = bucket
        self.players = {}
        members = {str(member) for member in bucket.get('activity_members', ())}
        wars = sorted(bucket.get('activity_wars', {}).values(),
                      key=lambda war: (war.get('seasonId') or 0, war.get('bTimeId') or 0), reverse=True)
        for war in wars:
            for row in war['rows']:
                player = str(row['id'])
                if self.include_former_members or player in members:
                    self.players.setdefault(player, []).append((war, row))
        if self.selected_player not in self.players:
            self.selected_player = None
        self.export_web.setEnabled(bool(self.players))
        if self._defer_hidden and not self.isVisible():
            self._summary_pending = True
            return
        self._fill_summary()

    def showEvent(self, event):
        super().showEvent(event)
        if self._summary_pending:
            self._fill_summary()

    def export_html(self):
        if not self.players:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, '导出血月积极度考核',
            f'血月积极度考核_{datetime.now():%Y%m%d_%H%M%S}.html', 'HTML 网页 (*.html)')
        if not path:
            return
        if not path.lower().endswith('.html'):
            path += '.html'
        try:
            mode = {mean: 'mean', max: 'max', min: 'min'}[self.mode]
            export_activity_html(path, self.bucket, METRICS, BREAKDOWN, self.average_drop,
                                 mode=mode, hints=METRIC_HINTS,
                                 include_former_members=self.include_former_members)
        except (OSError, ValueError) as exc:
            self.message.setText(f'网页导出失败：{exc}')
        else:
            self.message.setText(f'网页已导出：{path}')

    def _set_mode(self, mode):
        self.mode = mode
        self.average_drop_input.setEnabled(mode is mean)
        self.refresh_metric_cells()

    def _set_include_former_members(self, enabled):
        try:
            self.insight.store.set_activity_include_former_members(enabled)
        except OSError as exc:
            self.include_former.blockSignals(True)
            self.include_former.setChecked(self.include_former_members)
            self.include_former.blockSignals(False)
            self.message.setText(f'名单设置保存失败：{exc}')
            return
        self.include_former_members = enabled
        self.show_bucket(self.bucket)
        if not self.loading:
            self._show_cached_scope()

    def _show_cached_scope(self):
        scope = '全部历史结算成员' if self.include_former_members else '上次保存的在籍名单'
        self.message.setText(f'按{scope}显示本地战绩，共 {len(self.players)} 位玩家。')

    def _set_average_drop(self, count):
        try:
            self.insight.store.set_activity_average_drop(count)
        except OSError as exc:
            self.average_drop_input.blockSignals(True)
            self.average_drop_input.setValue(self.average_drop)
            self.average_drop_input.blockSignals(False)
            self.message.setText(f'剔除场次保存失败：{exc}')
            return
        self.average_drop = count
        self.refresh_metric_cells()

    def _metric_item(self, key, battles):
        values = [row[key] for _, row in battles if row.get(key) is not None]
        count = len(values)
        dropped = min(self.average_drop, count) if self.mode is mean else 0
        if dropped:
            values = sorted(values)[dropped:]
        item = _item(self.mode(values) if values else None)
        tooltip = f'{count} / {len(battles)} 场有数据'
        if dropped:
            tooltip += f' · 剔除最低 {dropped} 场 · {len(values)} 场纳入平均'
        item.setToolTip(tooltip)
        return item

    def refresh_metric_cells(self, keys=None):
        if self._summary_pending or (self._defer_hidden and not self.isVisible()):
            self._summary_pending = True
            return
        table = self.summary
        table.setSortingEnabled(False)
        for index in range(table.rowCount()):
            player = table.item(index, 1).data(Qt.ItemDataRole.UserRole)
            for column, (key, _) in enumerate(METRICS, start=len(SUMMARY_IDENTITY_HEADERS)):
                if keys is None or key in keys:
                    current = table.item(index, column)
                    metric = self._metric_item(key, self.players[player])
                    current.setData(Qt.ItemDataRole.DisplayRole, metric.data(Qt.ItemDataRole.DisplayRole))
                    current.setToolTip(metric.toolTip())
        table.setSortingEnabled(True)
        self._fill_details()

    def _fill_summary(self):
        self._summary_pending = False
        table = self.summary
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(self.players))
        font = table.fontMetrics()
        ratings = self.bucket.get('activity_ratings', {})
        powers = self.bucket.get('activity_member_powers', {})
        for index, (player, battles) in enumerate(self.players.items()):
            name = next((row['name'] for _, row in battles if row.get('name')), player)
            player_item = _item(name)
            player_item.setData(Qt.ItemDataRole.UserRole, player)
            player_item.setToolTip(player)
            table.setItem(index, 0, _item(''))
            table.setItem(index, 1, player_item)
            power = powers.get(player)
            power_item = _item(power)
            if power is not None:
                power_item.setToolTip(str(power))
            table.setItem(index, POWER_COLUMN, power_item)
            table.setItem(index, 3, _item(len(battles)))
            for column, (key, _) in enumerate(METRICS, start=len(SUMMARY_IDENTITY_HEADERS)):
                table.setItem(index, column, self._metric_item(key, battles))
            combo = _RatingCombo()
            combo.setAccessibleName(f'{name}的考核状态')
            combo.addItems(RATINGS)
            combo.setCurrentText(ratings.get(player, RATINGS[0]))
            table.setCellWidget(index, 0, combo)
            self._color_row(index, combo.currentText())
            combo.currentTextChanged.connect(
                lambda rating, item=player_item: self._set_rating(item, rating))
        table.setSortingEnabled(True)
        table.resizeColumnsToContents()
        table.setColumnWidth(0, max(table.columnWidth(0), font.horizontalAdvance('不合格') + 48))
        for index in range(table.rowCount()):
            if table.item(index, 1).data(Qt.ItemDataRole.UserRole) == self.selected_player:
                table.selectRow(index)
                break
        table.blockSignals(False)
        self._fill_details()

    def _color_row(self, row, rating):
        color = RATING_COLORS.get(rating)
        for column in range(self.summary.columnCount()):
            item = self.summary.item(row, column)
            item.setBackground(QBrush(QColor(color)) if color else QBrush())
            item.setForeground(QBrush(QColor('#202020')) if color else QBrush())
        self.summary.cellWidget(row, 0).set_rating_style(rating)
        self.summary.viewport().update()

    def _set_rating(self, item, rating):
        player = item.data(Qt.ItemDataRole.UserRole)
        ratings = self.bucket.setdefault('activity_ratings', {})
        previous = ratings.get(player, RATINGS[0])
        ratings[player] = rating
        row = self.summary.row(item)
        try:
            self.insight.save()
        except OSError as exc:
            ratings[player] = previous
            combo = self.summary.cellWidget(row, 0)
            combo.blockSignals(True)
            combo.setCurrentText(previous)
            combo.blockSignals(False)
            self.message.setText(f'考核状态保存失败：{exc}')
            return
        self._color_row(row, rating)

    def _select_player(self, row, _column):
        item = self.summary.item(row, 1)
        if item is None:
            return
        player = item.data(Qt.ItemDataRole.UserRole)
        if player != self.selected_player:
            self.selected_player = player
            self._fill_details()

    def _fill_details(self):
        battles = self.players.get(self.selected_player, [])
        name = next((row['name'] for _, row in battles if row.get('name')), self.selected_player)
        self.detail_title.setText(f'{name} · 每场血月明细' if battles else '选择玩家查看每场血月明细')
        self.details.setRowCount(len(battles))
        for index, (war, row) in enumerate(battles):
            values = [war.get('seasonId'), war.get('name'), str(war['warId'])]
            values.extend(row.get(key) for key, _ in METRICS + BREAKDOWN)
            affiliation = battle_affiliation(self.bucket, war['warId'], row['id'], include_inferred=True)
            values.extend((affiliation['legionName'], affiliation.get('observedName') or row.get('name')))
            for column, value in enumerate(values):
                self.details.setItem(index, column, _item(value))
            self.details.item(index, self.details.columnCount()-2).setToolTip(
                affiliation['affiliationSource'] or '本场阴司未确认')
        self.details.resizeColumnsToContents()


async def load_activity(feature, session, generation):
    panel = feature.activity
    insight = feature.panel

    def current():
        return feature.current(session, generation)

    history = await feature.transport.season_insight('history', {'includeReportKeys': True})
    report_keys = set(history['reportKeys']) if 'reportKeys' in history else None
    pending_reports = set()
    if not current():
        return
    panel.message.setText('正在核对本阴司当前成员名单…')
    roster = await feature.transport.season_insight('legion_roster', {'own': True})
    if not current():
        return
    legion = str(history['legionId'])
    if roster['account'] != history['account'] or str(roster['legionId']) != legion:
        raise RuntimeError('当前角色或阴司已变更，请重新拉取')
    members = {str(player) for player in roster['memberIds']}
    account = feature.cache_account(history['account'])
    bucket = insight.cache.setdefault(account, {'wars': {}, 'ranks': {}, 'reports': {}})
    results = bucket.setdefault('activity_wars', {})
    legacy = feature.activity_settlements.cache['accounts'].get(account, {}) if feature.activity_settlements else {}
    live = {str(war['warId']): war for war in history['rows'] if str(war.get('legionId', legion)) == legion}
    cached_settlements = dict(legacy.get('results', {}))
    for key, group in bucket.get('legion_statistics', {}).items():
        war_id, _, legion_id = key.rpartition(':')
        if legion_id != legion or war_id in cached_settlements:
            continue
        rows = [row for row in group['rows'] if row.get('statisticsSource') == '服务端结算']
        if rows:
            cached_settlements[war_id] = dict(name=group.get('name') or war_id, rows=rows)
    wars = list(dict.fromkeys((*live, *cached_settlements, *results)))
    errors = []
    missing = []
    bucket['activity_members'] = sorted(members)
    bucket['activity_member_powers'] = roster.get('memberPowers', {})
    bucket['activity_updated_at'] = time.time()
    try:
        for index, war_id in enumerate(wars, 1):
            previous = results.get(war_id)
            entry = (live.get(war_id) or legacy.get('wars', {}).get(war_id) or bucket['wars'].get(war_id)
                     or previous or cached_settlements[war_id])
            settlement = previous or cached_settlements.get(war_id)
            battle_legion = (settlement or {}).get('legionId') or entry.get('legionId')
            panel.message.setText(f"读取本阴司结算 {index}/{len(wars)} · {entry['name']}")
            if war_id in live:
                try:
                    fresh = await feature.transport.season_insight('statistics', live[war_id])
                    if (str(fresh['warId']) != war_id or fresh['account'] != history['account'] or
                            str(fresh.get('legionId', legion)) != legion):
                        raise RuntimeError('返回的战场或账号与本次查询不匹配')
                    settlement = fresh
                    battle_legion = legion
                except Exception as exc:
                    # 各端会给 JS 异常加不同前缀。只识别本阴司结算的被动数据缺失提示。
                    if '游戏里还没打开过该场血月的本阴司战绩' in str(exc):
                        status = '沿用缓存' if settlement is not None else '暂未收录'
                        missing.append(f"{entry['name']}（{war_id}）：{status}")
                    else:
                        errors.append(f"{entry['name']}（{war_id}）结算：{exc}")
            if not current():
                return
            if settlement is None:
                continue
            old_rows = {str(row['id']): row for row in (previous or {}).get('rows', [])}
            rows = [_settlement_row(row, old_rows.get(str(row['id']))) for row in settlement['rows']]
            results[war_id] = dict(warId=war_id, name=entry['name'], seasonId=entry.get('seasonId'),
                                   bTimeId=entry.get('bTimeId'), legionId=battle_legion, rows=rows)
            if battle_legion:
                remember_affiliations(bucket, war_id, rows, SETTLEMENT, legion_id=battle_legion)
    finally:
        # Keep partial results on cancellation, without rewriting all accounts per war.
        await insight.save_activity()
        panel.show_bucket(bucket)

    panel.message.setText('本阴司结算已保存，正在后台读取玩家对战和守卫战报，补算活跃时长与主动复活。')
    include_former_members = panel.include_former_members
    await asyncio.sleep(0)
    dirty = False
    try:
        for index, (war_id, entry) in enumerate(results.items(), 1):
            member_rows = [row for row in entry['rows'] if include_former_members or str(row['id']) in members]
            for player_index, row in enumerate(member_rows, 1):
                if not current():
                    return
                panel.message.setText(f"后台补算 {index}/{len(results)} 场 · {entry['name']} · 玩家 {player_index}/{len(member_rows)}")
                updated = await _load_player_activity(feature, entry, row, account, session, generation,
                                                      war_id in live, errors, report_keys, pending_reports)
                if not current():
                    return
                if updated != row:
                    row.update(updated)
                    dirty = True
                if dirty and player_index % 10 == 0:
                    await insight.save_activity()
                    panel.refresh_metric_cells(BACKGROUND_METRICS)
                    dirty = False
                await asyncio.sleep(0)
            if dirty:
                await insight.save_activity()
                panel.refresh_metric_cells(BACKGROUND_METRICS)
                dirty = False
    finally:
        if dirty:
            await insight.save_activity()
            panel.refresh_metric_cells(BACKGROUND_METRICS)
    panel.message.setToolTip('\n'.join(errors[:10] + missing))
    scope = '含当前不在籍' if panel.include_former_members else '当前在籍'
    message = f'已收录 {len(results)}/{len(wars)} 场本阴司战绩 · {len(panel.players)} 位玩家有战绩（{scope}）。'
    if missing:
        message += f' {len(missing)} 场未收到最新结算，请在游戏里打开对应场次的本阴司战绩。'
    if pending_reports:
        message += f' {len(pending_reports)} 人次的战报尚未收齐，可在游戏内查看对应战报并翻页补全。'
    if errors:
        LOG.warning('血月积极度部分读取失败：%s', errors[:10])
        message += f' {len(errors)} 项读取失败，已保留可用缓存。'
    panel.message.setText(message + ' 各项统计使用有数据的场次，缺失值显示 —。')
