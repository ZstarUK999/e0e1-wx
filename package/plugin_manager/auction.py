"""阴司拍卖助手：GUI只选择/控制，精确定时在游戏VM执行。"""
from __future__ import annotations
import asyncio
import json
import logging
import time
from collections import Counter
from PySide6.QtCore import Qt, Signal, QTimer, QSignalBlocker
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QComboBox
from package.daily_tasks.scheduler import RetryableTaskError, TaskResult

LOG=logging.getLogger('plugin_manager')


def _points_text(num):
    return f'{num/10000:g}万' if num >= 10000 else str(num)


def theater_target(plan):
    """所选（或自动识别的）战场段位与累计魂魄；未知时返回 None。"""
    level = plan.get('level') or plan.get('my_level') or 0
    points = plan.get('points', -1)
    if points < 0:
        points = plan.get('my_points', -1)
    return level, points


def theater_catalog(plan):
    """酆都目录 = 所选段位的战场拍品 + 累计魂魄达到的各档阴司拍品；键与游戏列表一致（cfgId:同cfgId序号）。"""
    level, points = theater_target(plan)
    current = next((item for item in plan.get('levels', []) if item['id'] == level), None)
    if current is None:
        return {}
    counts = Counter(current['lots'])
    for tier in current['tiers']:
        if points >= 0 and tier['num'] <= points:
            counts.update(tier['lots'])
    items = plan.get('items', {})
    return {f'{cfg}:{i}': dict(items[str(cfg)]) for cfg in sorted(counts) if str(cfg) in items for i in range(counts[cfg])}

class AuctionPanel(QWidget):
    requested = Signal(str, object)
    def __init__(self, store=None, *, kind='war'):
        super().__init__()
        self.kind=kind
        self.task_id = 'fengdu_auction_prepare' if kind == 'theater' else 'auction_prepare'
        self.poll_key='fengdu_auction_poll' if kind=='theater' else 'auction_poll'
        self.title='酆都拍卖' if kind=='theater' else '拍卖助手'
        self.location='阴司 → 拍卖行 → 酆都战场' if kind=='theater' else '阴司 → 拍卖行'
        self.store=store
        saved = store.snapshot()['auction'][kind] if store is not None else {}
        self.catalog = saved.get('catalog', {})
        self.rows=[];self.checked=set(saved.get('selected', []));self.stamp=0;self.server_now=0;self.running=False;self.ready=False
        self.connected = False
        self.auction_visible = False
        self.next_open = 0
        layout=QVBoxLayout(self)
        title=QLabel(self.title);title.setObjectName('panelTitle');layout.addWidget(title)
        note=QLabel('可在上架前勾选目录商品并点击开始。检测到本场开拍时间后自动进入拍卖行，按商品、序号和一口价匹配。优先读现有拍品，缺少真实列表时每500ms最多查询一次，开拍前100ms开始购买，只用真实ID下单，每件最多2次、间隔100ms。进场后离开、断线或关闭助手即停止。')
        note.setWordWrap(True);layout.addWidget(note)
        self.plan = saved.get('plan', {}) if kind == 'theater' else {}
        if kind=='theater':
            note.setText('按战场段位与本阴司累计魂魄档位拼出商品目录，可在上架前勾选并点击开始：到开拍时间（周一20:00）自动进入「阴司 → 拍卖行 → 酆都战场」，按商品、序号和一口价匹配真实拍品，开拍前100ms开始购买，每件最多2次、间隔100ms。档位按累计计算，达到高档时包含低档拍品；实际未上架的拍品会自动跳过。达到月限购、离开页签或断开连接时停止。')
            row = QHBoxLayout()
            self.level_combo = QComboBox(); self.points_combo = QComboBox()
            for label, combo in (('战场段位', self.level_combo), ('累计魂魄档位', self.points_combo)):
                row.addWidget(QLabel(label)); row.addWidget(combo, 1)
            layout.addLayout(row)
            self.level_combo.currentIndexChanged.connect(lambda _i: self._choose_plan('level', self.level_combo))
            self.points_combo.currentIndexChanged.connect(lambda _i: self._choose_plan('points', self.points_combo))
        self.message=QLabel('等待连接游戏并进入拍卖行');self.message.setWordWrap(True);layout.addWidget(self.message)
        self.table=QTableWidget(0,7);self.table.setHorizontalHeaderLabels(['选择','拍品','一口价','开拍倒计时','数据','拍品ID','状态'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide();layout.addWidget(self.table,1)
        buttons=QHBoxLayout();self.start=QPushButton('开始：一口价购买所选拍品');self.stop=QPushButton('停止');self.refresh=QPushButton('打开拍卖并读取')
        for b in (self.start,self.stop,self.refresh):buttons.addWidget(b)
        layout.addLayout(buttons)
        self.start.clicked.connect(self._start);self.stop.clicked.connect(lambda:self.requested.emit('stop',{}));self.refresh.clicked.connect(lambda:self.requested.emit('prepare',{}))
        self.table.itemChanged.connect(self._check)
        self.timer=QTimer(self);self.timer.setInterval(100);self.timer.timeout.connect(self._countdown)
        self._last_status = {}
        if kind == 'theater':
            self._apply_plan()
        self.show_status({})
        self.set_ready(False)

    def _fill_combo(self, combo, entries, value):
        with QSignalBlocker(combo):
            combo.clear()
            for text, data in entries:
                combo.addItem(text, data)
            index = combo.findData(value)
            combo.setCurrentIndex(index if index >= 0 else 0)

    def _apply_plan(self):
        """按计划刷新两个下拉框，并在目录变化时整体替换已保存的目录。"""
        plan = self.plan
        levels = plan.get('levels', [])
        names = {item['id']: item['name'] for item in levels}
        mine = names.get(plan.get('my_level', 0))
        self._fill_combo(self.level_combo, [(f'自动（{mine}）' if mine else '自动（未识别）', 0),
                                            *((item['name'], item['id']) for item in levels)], plan.get('level', 0))
        level, _points = theater_target(plan)
        tiers = next((item['tiers'] for item in levels if item['id'] == level), [])
        my_points = plan.get('my_points', -1)
        self._fill_combo(self.points_combo, [(f'自动（累计{my_points}）' if my_points >= 0 else '自动（未识别）', -1),
                                             ('未达到任何档位', 0),
                                             *((f'累计≥{_points_text(t["num"])}', t['num']) for t in tiers if t['num'] > 0)],
                         plan.get('points', -1))
        catalog = {key: {'name': item['name'], 'price': item['price']} for key, item in theater_catalog(plan).items()}
        if catalog != self.catalog:
            self.catalog = catalog
            if self.store is not None:
                try:
                    self.store.set_auction(self.kind, catalog=catalog, replace_catalog=True)
                except (OSError, ValueError) as exc:
                    LOG.warning('保存%s目录失败：%s', self.title, exc)

    def _save_plan(self, plan):
        if plan == self.plan:
            return
        self.plan = plan
        if self.store is not None:
            try:
                self.store.set_auction(self.kind, plan=plan)
            except (OSError, ValueError) as exc:
                LOG.warning('保存%s目录计划失败：%s', self.title, exc)
        self._apply_plan()

    def _choose_plan(self, field, combo):
        if self.running or self.waiting:
            return
        value = combo.currentData()
        if value is None or value == self.plan.get(field):
            return
        self._save_plan({**self.plan, field: int(value)})
        self.show_status(self._last_status)

    def _accept_plan(self, raw):
        """接收游戏配置：段位、各档拍品、名价，以及当前识别到的本阴司段位与累计魂魄。"""
        if not isinstance(raw, dict) or raw.get('error'):
            return
        try:
            levels = [{'id': int(item['id']), 'name': str(item['name']), 'lots': [int(v) for v in item['lots']],
                       'tiers': [{'num': int(t['num']), 'lots': [int(v) for v in t['lots']]} for t in item['tiers']]}
                      for item in raw.get('levels', [])]
            items = {str(int(key)): {'name': str(item['name']), 'price': str(item['price'])}
                     for key, item in (raw.get('items') or {}).items()}
        except (KeyError, TypeError, ValueError):
            return
        plan = {**self.plan, 'levels': levels or self.plan.get('levels', []), 'items': items or self.plan.get('items', {})}
        if raw.get('myLevel'):
            plan['my_level'] = int(raw['myLevel'])
        if raw.get('myPoints') is not None:
            plan['my_points'] = max(0, int(raw['myPoints']))
        self._save_plan({'level': 0, 'points': -1, 'my_level': 0, 'my_points': -1, **plan})

    def _check(self,item):
        if item.column()!=0:return
        key=item.data(Qt.UserRole)
        checked = set(self.checked)
        if item.checkState()==Qt.Checked:checked.add(key)
        else:checked.discard(key)
        if self.store is not None:
            try:
                self.store.set_auction(self.kind, selected=sorted(checked))
            except (OSError, ValueError) as exc:
                self.message.setText(f'保存预选失败：{exc}')
                self.table.blockSignals(True)
                item.setCheckState(Qt.Checked if key in self.checked else Qt.Unchecked)
                self.table.blockSignals(False)
                return
        self.checked = checked
        self._sync_start()

    def _selected(self):
        rows = self.display_rows
        return [r for r in rows if r['key'] in self.checked and not r.get('limited') and not (r.get('result') or 0)>0]

    def _sync_start(self):
        self.start.setEnabled(self.ready and not self.running and not self.waiting and bool(self._selected()))

    def _start(self):
        selected = self._selected()
        keys = [r['key'] for r in selected]
        if (self.kind == 'war' and any(r.get('catalog_only') or not r.get('start') for r in selected)) or (
                self.kind == 'theater' and (not self.auction_visible or any(r.get('catalog_only') for r in selected))):
            keys = [dict(key=r['key'], name=r['name'], price=r['price']) for r in selected]
        if not keys:self.message.setText('请先勾选要一口价购买的拍品');return
        self.requested.emit('arm',{'keys':keys})
    def set_ready(self,ready):
        self.connected = bool(ready)
        enabled=self.store is not None and self.store.snapshot('ui')['ui'].get(self.poll_key, False)
        self.ready=bool(ready) and enabled
        self._sync_timer()
        self._sync_start()
        self.stop.setEnabled(self.ready);self.refresh.setEnabled(self.ready)
        if not ready:
            self.next_open = 0
            self.auction_visible = False
            self.message.setText('可提前勾选目录商品；连接游戏后读取本场拍品')
    def show_status(self,data):
        self.auction_visible = bool(data.get('visible'))
        self.waiting = bool(data.get('waiting'))
        self.running=bool(data.get('running'));self.rows=data.get('rows',[])
        self.server_now=float(data.get('now',0));self.stamp=time.monotonic()
        self.next_open = float(data.get('nextOpen', 0) or 0)
        self._last_status = data
        if self.kind == 'theater':
            # 酆都目录只由段位与魂魄档位决定；真实拍品直接叠加显示。
            if 'plan' in data:
                self._accept_plan(data['plan'])
            catalog = {}
        else:
            catalog = {row['key']: {'name': str(row.get('name', '')), 'price': str(row.get('price', ''))}
                       for row in data.get('catalog', self.rows)}
        if any(self.catalog.get(key) != item for key, item in catalog.items()):
            if self.store is not None:
                try:
                    self.store.set_auction(self.kind, catalog=catalog)
                except (OSError, ValueError) as exc:
                    LOG.warning('保存%s目录失败：%s', self.title, exc)
            self.catalog.update(catalog)
        jobs={j['key']:j for j in data.get('jobs',[])}
        live = {row['key']: row for row in self.rows}
        self.display_rows = [live[key] if key in live else {'key': key, **self.catalog[key], 'catalog_only': True}
                             for key in dict.fromkeys([*live, *self.catalog])]
        # Server time changes every poll. Only rebuild when displayed data changes.
        signature = (self.running, self.waiting, frozenset(self.checked),
                     tuple(tuple(row.get(k) for k in ('key', 'name', 'price', 'id', 'limited',
                           'result', 'catalog_only', 'preview')) for row in self.display_rows),
                     tuple((key, job.get('status'), job.get('sent', 0)) for key, job in jobs.items()))
        if signature != getattr(self, '_table_signature', None):
            with QSignalBlocker(self.table):
                self._rebuild_rows(jobs)
            self._table_signature = signature
        self._countdown()
        self.set_ready(self.connected)
        self._update_message(data)

    def _sync_timer(self):
        active = self.ready and self.isVisible() and bool(self.display_rows)
        if active and not self.timer.isActive():
            self.timer.start()
        elif not active:
            self.timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._countdown()
        self._sync_timer()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def _rebuild_rows(self, jobs):
        self.table.setRowCount(len(self.display_rows))
        for i,r in enumerate(self.display_rows):
            check=QTableWidgetItem();check.setData(Qt.UserRole,r['key']);check.setFlags(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if r['key'] in self.checked else Qt.Unchecked)
            if self.running or self.waiting:check.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(i,0,check)
            job=jobs.get(r['key'],{})
            state=job.get('status') or ('待确认上架' if r.get('catalog_only') else '已达限购' if r.get('limited') else '已成交' if (r.get('result') or 0)>0 else '待选择')
            if job:
                state += f" · 实发{job.get('sent',0)}次"
            data_type = '商品目录' if r.get('catalog_only') else '本场预览' if r.get('preview') else '本场拍品'
            values=[str(r.get('name','')),str(r.get('price','')), '', data_type, '—' if r.get('preview') else str(r.get('id','—')),state]
            for col,text in enumerate(values,1):self.table.setItem(i,col,QTableWidgetItem(text))

    def _update_message(self, data):
        if self.waiting:
            self.message.setText('已启动，等待本场上架。检测到开拍时间后将自动进入拍卖行并锁定所选拍品。')
        elif data.get('visible'):
            if not self.ready:
                self.message.setText('已进入本场拍卖。开启拍卖助手开关后可点击「开始」。')
            elif self.kind=='theater':
                self.message.setText('正在等待开拍或执行购买；每件最多2次请求' if self.running else '勾选酆都拍品后点击开始。使用真实拍品ID，开拍前100ms尝试购买。')
            else:self.message.setText('正在等待/查询真实拍品；每件最多2次购买请求' if self.running else '勾选拍品后点击开始。预览ID不会用于购买。')
        elif self.kind == 'war':
            self.message.setText('勾选目录商品后点击开始，助手将自动等待上架并进入拍卖行。' if self.ready else '请先启用拍卖助手并连接游戏。')
        elif not self.catalog:
            self.message.setText('连接游戏后读取酆都战场配置；也可选择战场段位与累计魂魄档位生成目录。')
        else:self.message.setText('勾选目录商品后点击开始，到开拍时间自动进入酆都拍卖页签并匹配真实拍品。' if self.ready else '可提前勾选商品；启用酆都拍卖并连接游戏后才能开始。')
    def _countdown(self):
        now=self.server_now+(time.monotonic()-self.stamp)*1000
        for i,r in enumerate(self.display_rows):
            start=float(r.get('start',0));left=max(0,start-now)
            text=f'{left/1000:.1f}s' if start>0 and left>0 else ('已开拍' if start>0 else '未知')
            item=self.table.item(i,3)
            if item and item.text() != text:item.setText(text)

    def seconds_to_open(self):
        elapsed = time.monotonic() - self.stamp
        if self.connected and self.next_open > 0 and elapsed < 12:
            return (self.next_open - self.server_now) / 1000 - elapsed

class AuctionFeature:
    def __init__(self,transport,state,panel):
        self.transport,self.state,self.panel=transport,state,panel;self.job=None
        self._job_signature=None;self._audit_cursor={};self._last_poll_error=None
        self._touched=False
        panel.requested.connect(self.request)
    async def _call(self,op,args):
        if self.panel.kind=='theater':
            return await self.transport.auction_call(op,args,kind='theater')
        return await self.transport.auction_call(op,args)
    def request(self,op,args):
        if op!='stop' and not self.panel.store.snapshot('ui')['ui'].get(self.panel.poll_key, False):
            self.panel.message.setText('请先开启'+self.panel.title);return
        if not self.state.installed or self.state.closing:
            self.panel.message.setText('请先连接游戏');return
        if self.job and not self.job.done():return
        LOG.info('%s操作：%s %s',self.panel.title,op,json.dumps(args,ensure_ascii=False))
        self.job=asyncio.create_task(self.command(op,args))
    def _accept(self,result):
        # Persist VM audit events even on transports without console forwarding.
        for entry in result.get('audit',[]):
            trace=entry.get('traceId','legacy');seq=entry.get('seq',0)
            if seq>self._audit_cursor.get(trace,0):
                LOG.info('%s事件：%s',self.panel.title,json.dumps(entry,ensure_ascii=False,sort_keys=True))
                self._audit_cursor[trace]=seq
        if len(self._audit_cursor)>20:
            self._audit_cursor={trace:self._audit_cursor[trace]}
        signature=json.dumps(result.get('jobs',[]),ensure_ascii=False,sort_keys=True)
        if signature!=self._job_signature:
            self._job_signature=signature
            if result.get('jobs'):LOG.info('%s状态：%s',self.panel.title,signature)
        self.panel.show_status(result)
    async def command(self,op,args):
        if op!='stop' and not self.panel.store.snapshot('ui')['ui'].get(self.panel.poll_key, False):return
        self._touched=True
        self.panel.start.setEnabled(False)
        try:
            result=await self._call(op,args)
            if result is None:raise RuntimeError('游戏未连接')
            if op!='stop' and not self.panel.store.snapshot('ui')['ui'].get(self.panel.poll_key, False):
                await self._call('stop',{})
                self._touched=False
                return
            if not self.state.closing:self._accept(result)
        except Exception as exc:
            LOG.exception('%s操作失败：%s',self.panel.title,op)
            self.panel.message.setText(f'{self.panel.title}：{exc}')
        finally:self.panel.set_ready(bool(self.state.installed) and not self.state.closing)
    async def poll(self, *, read_daily=True):
        ready=bool(self.state.installed) and not self.state.closing;self.panel.set_ready(ready)
        config = self.panel.store.snapshot('ui', 'daily') if read_daily else self.panel.store.snapshot('ui')
        if not config['ui'].get(self.panel.poll_key, False):
            if ready and self._touched:
                try:
                    await self._call('stop',{})
                    self._touched=False
                    self.panel.show_status({})
                except Exception as exc:
                    LOG.warning('停止%s未确认，下次继续清理：%s',self.panel.title,exc)
                    return
            if not read_daily or not config['daily']['tasks'].get(self.panel.task_id, {}).get('enabled'):
                return
        if not ready or (self.job and not self.job.done()):return
        self._touched = config['ui'].get(self.panel.poll_key, False)
        try:
            result=await self._call('status',{})
            if result is None:raise RuntimeError('游戏未连接')
            if not self.state.closing:self._accept(result)
            self._last_poll_error=None
        except Exception as exc:
            message=str(exc)
            if message!=self._last_poll_error:LOG.warning('读取拍卖行失败：%s',message)
            self._last_poll_error=message
            self.panel.message.setText(f'读取拍卖行失败：{exc}')
    async def close(self):
        try:
            if self.state.installed and self._touched:
                result=await self._call('stop',{})
                if result:self._accept(result)
        except Exception as exc:LOG.warning('%s退出停止未确认：%s',self.panel.title,exc)


class AuctionPrepareTask:
    def __init__(self, transport, panel):
        self.transport, self.panel = transport, panel
        self.prepared_open = None
        self.hold_until = 0.0

    def seconds_to_open(self):
        return self.panel.seconds_to_open() if self.panel.checked or not self.panel.catalog else None

    async def run(self, context, *, force_trigger=False):
        if not self.panel.checked and self.panel.catalog and not force_trigger:
            return TaskResult('skipped', '请先在拍卖面板勾选商品', safe_to_resume=True)
        remaining = self.seconds_to_open()
        opening = self.panel.next_open
        if context.stop_requested() or (not force_trigger and (remaining is None or not 0 < remaining <= 60)):
            return TaskResult('skipped', '当前不在开拍前一分钟内', safe_to_resume=True)
        try:
            status = await self.transport.auction_call('prepare', {}, kind=self.panel.kind)
        except (RuntimeError, TimeoutError) as exc:
            raise RetryableTaskError(str(exc)) from exc
        if not status or not status.get('visible'):
            raise RetryableTaskError('游戏尚未确认已进入拍卖页签')
        self.panel.show_status(status)
        if not force_trigger:
            self.prepared_open = opening
            self.hold_until = time.monotonic() + max(0, (opening - self.panel.server_now) / 1000) + 60
        message = (f'已进入拍卖页签，保留 {len(self.panel.checked)} 项预选' if self.panel.checked else
                   '已进入拍卖页签，等待本场商品目录')
        return TaskResult(message=message, safe_to_resume=True)
