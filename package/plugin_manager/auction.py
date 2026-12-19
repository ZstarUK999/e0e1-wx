"""阴司拍卖助手：GUI只选择/控制，精确定时在游戏VM执行。"""
from __future__ import annotations
import asyncio
import json
import logging
import time
from PySide6.QtCore import Qt, Signal, QTimer, QSignalBlocker
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView
from package.daily_tasks.scheduler import RetryableTaskError, TaskResult

LOG=logging.getLogger('plugin_manager')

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
        if kind=='theater':
            note.setText('进入游戏「阴司 → 拍卖行 → 酆都战场」后读取真实拍品。勾选拍品并开始后，开拍前100ms开始执行一口价购买，每件最多2次、间隔100ms。支持已开拍且未结束的拍品；达到月限购、切换页签或断开连接时停止。')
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
        self.show_status({})
        self.set_ready(False)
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
        rows = self.display_rows if self.kind == 'war' else self.rows
        return [r for r in rows if r['key'] in self.checked and not r.get('limited') and not (r.get('result') or 0)>0]

    def _sync_start(self):
        self.start.setEnabled(self.ready and not self.running and not self.waiting and bool(self._selected()))

    def _start(self):
        selected = self._selected()
        keys = [r['key'] for r in selected]
        if self.kind == 'war' and any(r.get('catalog_only') or not r.get('start') for r in selected):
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
        else:self.message.setText(f'可提前勾选商品。进入「{self.location}」后确认本场拍品。')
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
