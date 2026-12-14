"""阴司透视：公开预览、已浏览快照和成员页签。"""
from __future__ import annotations
import asyncio
import csv
import json
import logging
import math
import os
import tempfile
import time
from datetime import datetime
from io import StringIO
from pathlib import Path
from PySide6.QtCore import QIODevice, QSaveFile, Qt, Signal
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox,QPushButton,QLabel,QTabWidget,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QDialog,QListWidget,QListWidgetItem

LOG=logging.getLogger('plugin_manager')
from .power_format import format_power
COLUMNS=[('id','玩家ID'),('name','名字'),('fightPower','战力（万）'),('personalInfluence','个人势力值（万）'),('maxFightPower','历史最高战力（万）'),('level','等级'),('sName','服务器'),('job','职位'),('isOnline','在线状态'),('lastOnlineTime','最后在线'),('joinTime','加入时间'),('contribDay','今日贡献'),('contrib','总贡献'),('passStageId','通关关卡ID'),('membershipSource','成员来源'),('membershipStatus','归属状态')]
MEMBER_POWER_FIELDS={'fightPower','personalInfluence','maxFightPower'}
MEMBER_DETAIL_FIELDS=MEMBER_POWER_FIELDS | {'name','level'}
MEMBER_STATUS_COLUMN=next(index for index,(key,_) in enumerate(COLUMNS) if key=='membershipStatus')
JOBS={0:'无',1:'阎君',2:'判官',3:'拘魂使',9:'成员'}

class LegionHistory:
    def __init__(self,path):
        self.path=Path(path);self.rows={}
        try:
            data=json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data,dict):self.rows={str(k):v for k,v in data.items() if str(k).isdigit() and isinstance(v,dict) and isinstance(v.get('members'),list)}
        except (OSError,ValueError):pass
    def searches(self,platform):
        history=[]
        for row in self.rows.values():
            searches=row.get('searches')
            stamp=searches.get(platform) if isinstance(searches,dict) else row.get('saved_at')
            if stamp:history.append((stamp,row))
        return sorted(history,key=lambda entry:entry[0],reverse=True)

    def save(self,data,*,search_platform=None,refreshed=True):
        stamp=datetime.now().isoformat(timespec='seconds')
        previous=self.rows.get(str(data['id']))
        row=dict(data)
        if refreshed or not row.get('saved_at'):row['saved_at']=stamp
        if search_platform or not previous or 'searches' in previous:
            searches=dict((previous or {}).get('searches',{}))
            if search_platform:searches[search_platform]=stamp
            row['searches']=searches
        rows={**self.rows,str(row['id']):row}
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(dir=self.path.parent,prefix=self.path.name,suffix='.tmp')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(rows,f,ensure_ascii=False,allow_nan=False)
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        self.rows=rows
        return row

class NumericItem(QTableWidgetItem):
    def __lt__(self,other):
        left=self.data(Qt.ItemDataRole.UserRole);right=other.data(Qt.ItemDataRole.UserRole)
        if isinstance(left,(int,float)) and isinstance(right,(int,float)):return left<right
        try:return float(self.text())<float(other.text())
        except ValueError:return self.text()<other.text()

class LegionPanel(QWidget):
    requested=Signal(str)
    def __init__(self,store):
        super().__init__();self.store=store;self.history=LegionHistory(store.path.with_name('legion_history.json'));self.selected=None
        layout=QVBoxLayout(self);top=QHBoxLayout();layout.addLayout(top)
        top.addWidget(QLabel('阴司'))
        self.selector=QComboBox();self.selector.setEditable(True);self.selector.setInsertPolicy(QComboBox.InsertPolicy.NoInsert);self.selector.lineEdit().setPlaceholderText('输入阴司名称或ID，或选择已浏览阴司');self.selector.setMinimumWidth(260);top.addWidget(self.selector,1)
        self.query=QPushButton('查询 / 刷新');top.addWidget(self.query)
        self.search_history=QPushButton('搜索历史');top.addWidget(self.search_history)
        self.search_history.clicked.connect(self._show_search_history)
        self.summary=QLabel('在游戏中打开阴司详情，或输入阴司名称或ID查询');self.summary.setWordWrap(True);self.summary.setTextFormat(Qt.TextFormat.PlainText);layout.addWidget(self.summary)
        self.message=QLabel('历史记录可离线查看，查询需要连接游戏');self.message.setWordWrap(True);layout.addWidget(self.message)
        self.tabs=QTabWidget();layout.addWidget(self.tabs,1)
        self.table=QTableWidget(0,len(COLUMNS));self.table.setHorizontalHeaderLabels([t for _,t in COLUMNS]);self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.table.setAlternatingRowColors(True);self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.table.verticalHeader().hide()
        member_page = QWidget()
        member_layout = QVBoxLayout(member_page)
        self.export_members = QPushButton('导出成员 CSV')
        self.export_members.setEnabled(False)
        self.export_members.clicked.connect(self.export_members_csv)
        member_layout.addWidget(self.export_members, alignment=Qt.AlignmentFlag.AlignRight)
        member_layout.addWidget(self.table, 1)
        self.tabs.addTab(member_page, '阴司成员')
        from .legion_scan import LegionScanPanel
        self.scan=LegionScanPanel(store.path.with_name('legion_scan.sqlite3'))
        self.tabs.addTab(self.scan,'区段扫描')
        from .legion_boss import LegionBossPanel
        self.boss=LegionBossPanel()
        self.tabs.addTab(self.boss,'跨服战场')
        from .legion_bloodmoon import LegionBloodmoonPanel
        self.bloodmoon=LegionBloodmoonPanel(store.path.with_name('legion_bloodmoon.json'))
        self.tabs.addTab(self.bloodmoon,'血月统计')
        self.query.clicked.connect(self._request);self.selector.lineEdit().returnPressed.connect(self._request);self.selector.activated.connect(self._choose)
        self._reload()
        if self.selector.count():self.show_data(self.history.rows[self.selector.itemData(0)])
    def _reload(self):
        self.selector.blockSignals(True);self.selector.clear()
        for row in sorted(self.history.rows.values(),key=lambda r:r.get('saved_at',''),reverse=True):self.selector.addItem(f"{row.get('name') or '未命名阴司'} · {row['id']}",str(row['id']))
        index=self.selector.findData(self.selected)
        if index>=0:self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
    def _choose(self,index):
        key=self.selector.itemData(index)
        if key in self.history.rows:self.show_data(self.history.rows[key]);self.message.setText('已显示本地快照；点击查询 / 刷新获取最新数据')
    def _show_search_history(self):
        history=self.history.searches(self.scan.db.platform)
        if not history:
            self.message.setText('暂无阴司搜索历史');return
        dialog=QDialog(self)
        dialog.setWindowTitle('阴司搜索历史')
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.resize(460,320)
        results=QListWidget(dialog)
        QVBoxLayout(dialog).addWidget(results)
        for stamp,data in history:
            item=QListWidgetItem(f"{data.get('name') or '未命名阴司'} · {data['id']} · {stamp.replace('T',' ')}")
            item.setData(Qt.ItemDataRole.UserRole,str(data['id']))
            results.addItem(item)

        def open_result(item):
            lid=item.data(Qt.ItemDataRole.UserRole)
            self.show_data(self.history.rows[lid])
            dialog.accept()
            self.requested.emit(lid)

        results.itemDoubleClicked.connect(open_result)
        dialog.open()

    def _request(self):
        text=self.selector.currentText().strip();index=self.selector.currentIndex()
        key=self.selector.itemData(index) if index>=0 and text==self.selector.itemText(index) else text
        if not key:
            self.message.setText('请输入阴司名称或ID');return
        if key.lstrip('+-').isdecimal():
            if not key.isascii() or not key.isdecimal() or not 0<int(key)<=9007199254740991:
                self.message.setText('请输入有效的正整数阴司ID');return
            key=str(int(key))
        self.requested.emit(key)
    def remember_synced(self,groups):
        """血月同步后把各阴司记进阴司透视历史；已有快照只补搜索时间，不覆盖资料。"""
        platform=self.scan.db.platform
        for group in groups:
            lid=str(group['id']);previous=self.history.rows.get(lid)
            data=previous or dict(id=lid,name=group.get('name') or '',members=[])
            if not data.get('name') and group.get('name'):data=dict(data,name=group['name'])
            self.history.save(data,search_platform=platform,refreshed=False)
        self._reload()
    def accept(self,data,*,show=True,searched=False,refreshed=True):
        row=self.history.save(data,search_platform=self.scan.db.platform if searched else None,refreshed=refreshed)
        self._reload()
        if show:self.show_data(row)
    def show_data(self,data):
        self.selected=str(data['id']);index=self.selector.findData(self.selected)
        self.selector.blockSignals(True)
        if index>=0:self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
        self.summary.setText(f"{data.get('name','未知阴司')} · ID {self.selected} · 等级 {data.get('level','—')} · {data.get('sName') or data.get('serverId','—')}\n阎君：{data.get('leaderName','—')} · 人数 {data.get('memberNum',len(data['members']))}/{data.get('memberNumMax','—')} · 总战力 {format_power(data.get('fightPower'))}\n公告：{data.get('notice') or '无'}")
        synced=self.scan.db.bloodmoon_members(self.selected)
        members={str(row['id']):dict(row,membershipSource='阴司预览',membershipStatus='在阴司') for row in data['members']}
        for saved in synced:
            pid=str(saved['id'])
            row=members.setdefault(pid,dict(id=pid,membershipSource='血月探测',membershipStatus='待确认'))
            if saved['updated_at'] and (row['membershipSource']=='血月探测' or saved['updated_at']>=data.get('saved_at','')):
                if saved['legion_id']!=self.selected:
                    row['membershipStatus']='已离开'
                elif saved['found']:
                    row['membershipStatus']='在阴司'
            saved_fields=dict(name=saved['name'],fightPower=saved['power'],sName=saved['server_name'],
                sId=saved['server_no'],lastOnlineTime=saved['last_online_ms'],
                isOnline=None if saved['online'] is None else bool(saved['online']))
            for key,value in saved_fields.items():
                if row.get(key) in (None,'') and value not in (None,''):
                    row[key]=value
        for pid,(details,_) in self.scan.db.player_details(members).items():
            row=members[pid]
            for key,value in details.items():
                if row.get(key) in (None,''):
                    row[key]=value
        self.table.setSortingEnabled(False);self.table.setRowCount(len(members))
        for i,row in enumerate(members.values()):
            for j,(key,_) in enumerate(COLUMNS):
                value=row.get(key,'—')
                if key=='sName':value=row.get('sName') or row.get('sId','—')
                elif key=='job':value=JOBS.get(value,str(value))
                elif key=='isOnline':value=('在线' if value else '离线') if isinstance(value,bool) else '—'
                elif key in ('lastOnlineTime','joinTime') and isinstance(value,(int,float)):
                    try:value=datetime.fromtimestamp(value/1000 if value>1e12 else value).strftime('%Y-%m-%d %H:%M:%S') if value>0 else '—'
                    except (ValueError,OSError,OverflowError):value=str(value)
                item = NumericItem(str(value) if value is not None else '—')
                if key in MEMBER_POWER_FIELDS:
                    raw = row.get(key)
                    power = self._power_number(raw)
                    item.setText(f'{power / 10_000:.4f}'.rstrip('0').rstrip('.') if power is not None else '—')
                    item.setData(Qt.ItemDataRole.UserRole, power if power is not None else -1)
                    item.setToolTip(str(raw) if power is not None else '—')
                self.table.setItem(i, j, item)
        self.table.setSortingEnabled(True);self.table.sortItems(2,Qt.SortOrder.DescendingOrder)
        self.export_members.setEnabled(any(row['membershipStatus']!='已离开' for row in members.values()))
        total=data.get("memberNum",len(data["members"]))
        scope=f"预览成员 {len(data['members'])}/{total}（接口仅返回部分成员）" if isinstance(total,(int,float)) and total>len(data["members"]) else f"成员 {len(data['members'])}/{total}"
        if synced:
            imported=f'已同步血月名单 {len(synced)} 人'
            scope=f'{scope} · {imported}' if data['members'] else imported
        self.message.setText(f"本地快照：{data.get('saved_at','刚刚')} · {scope}；未返回字段显示 —")

    @staticmethod
    def _power_number(value):
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) and number >= 0 else None

    def export_members_csv(self):
        rows=[row for row in range(self.table.rowCount())
              if self.table.item(row,MEMBER_STATUS_COLUMN).text()!='已离开']
        if not rows:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, '导出阴司成员', f'阴司成员_{self.selected}.csv', 'CSV 文件 (*.csv)',
        )
        if not path:
            return
        if not path.lower().endswith('.csv'):
            path += '.csv'
        with StringIO(newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow([label for _, label in COLUMNS])
            for row in rows:
                writer.writerow(self._member_csv_cell(row, column) for column in range(len(COLUMNS)))
            content = stream.getvalue().encode('utf-8-sig')

        target = QSaveFile(path)
        if not target.open(QIODevice.OpenModeFlag.WriteOnly):
            self.message.setText(f'导出失败：{target.errorString()}')
            return
        if target.write(content) != len(content):
            target.cancelWriting()
            self.message.setText(f'导出失败：{target.errorString()}')
            return
        if not target.commit():
            self.message.setText(f'导出失败：{target.errorString()}')
            return
        self.message.setText(f'已导出 {len(rows)} 位成员：{path}')

    def _member_csv_cell(self, row, column):
        item = self.table.item(row, column)
        text = item.text()
        if text == '—':
            return ''
        if text.startswith(('\t', '\r', '\n')) or text.lstrip().startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠')):
            return "'" + text
        return text


class LegionFeature:
    def __init__(self,transport,state,panel):
        self.transport,self.state,self.panel=transport,state,panel;self.next_poll=0;self.signature=None;self.seen_session=None;self.observed_id=None;self.job=None
        self.pending_search=None
        panel.requested.connect(self.request)
        panel.boss.requested.connect(self.request_boss)
        panel.bloodmoon.requested.connect(self.request_bloodmoon)
        from .legion_scan import LegionScanner
        self.scanner=LegionScanner(transport,state,panel.scan)
    def request_bloodmoon(self,op,args):
        panel=self.panel.bloodmoon
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'season_insight'):
            panel.message.setText('请先连接游戏并完成挂载');return
        if self.job and not self.job.done():
            panel.message.setText('阴司查询正在进行，请稍后重试');return
        self.job=asyncio.create_task(self.fetch_bloodmoon(op,args))
    async def fetch_bloodmoon(self,op,args):
        panel=self.panel.bloodmoon;panel.busy(True);panel.message.setText('正在读取血月战场数据…');session=self.state.installed
        try:
            await self.scanner.wait_operation()
            if self.state.closing or session!=self.state.installed:return
            platform=getattr(self.transport,'platform_name',None) or getattr(self.transport,'channel',None) or 'wechat'
            if op=='statistics':
                history=await self.transport.season_insight('history',{})
                if self.state.closing or session!=self.state.installed:return
                account=platform+':'+history.get('account','unknown')
                if args.get('cacheAccount') and args['cacheAccount']!=account:
                    raise RuntimeError('当前角色或阴司已切换，请刷新血月战场列表')
            data=await self.transport.season_insight(op,{k:v for k,v in args.items() if k!='cacheAccount'})
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('未返回血月统计数据')
            if op=='history':panel.accept_history(dict(data,account=platform+':'+data.get('account','unknown')))
            else:panel.accept(dict(data,cacheAccount=account))
        except Exception as exc:
            panel.message.setText(f'读取失败：{exc}；已有结果为上次查询快照')
            LOG.warning('血月统计读取失败：%s',exc)
        finally:panel.busy(False)
    def request_boss(self):
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'legion_boss_read'):
            self.panel.boss.message.setText('请先连接游戏并完成挂载');return
        if self.job and not self.job.done():
            self.panel.boss.message.setText('阴司查询正在进行，请稍后刷新');return
        self.job=asyncio.create_task(self.fetch_boss())
    async def fetch_boss(self):
        panel=self.panel.boss;panel.refresh.setEnabled(False);panel.message.setText('正在拉取本阴司成员战报、战败次数、贡献排名及Boss伤害…');session=self.state.installed
        try:
            await self.scanner.wait_operation()
            if self.state.closing or session!=self.state.installed:return
            data=await self.transport.legion_boss_read()
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('未返回跨服 Boss 数据')
            panel.accept(data)
            LOG.info('跨服 Boss 参与情况查询完成：阴司=%s，成员=%s，排名=%s',data['legionId'],len(data['members']),len(data['ranks']))
            LOG.info('跨服战场成员战报：已读取%s/%s条，分页完整=%s，胜负完整=%s',
                     len(data.get('logs',[])),data.get('logTotal'),data.get('logComplete'),data.get('logResultsComplete'))
        except Exception as exc:
            panel.message.setText(f'查询失败：{exc}；已有结果为上次查询快照')
            LOG.warning('跨服战场 Boss 参与情况查询失败：%s',exc)
        finally:panel.refresh.setEnabled(True)
    def request(self,key):
        if self.state.closing:return
        if self.job and not self.job.done():
            if self.pending_search is None:self.job.add_done_callback(self._resume_search)
            self.pending_search=key
            return
        if not self.state.installed or not hasattr(self.transport,'legion_read'):
            try:
                known=self.scanner.db.find_bloodmoon_legion(key)
                data=self.panel.history.rows.get(known['id'] if known else key)
                if data or known:
                    self.panel.accept(data or dict(known,members=[]),searched=True,refreshed=False)
                    self.panel.message.setText(self.panel.message.text()+'；连接游戏后可补查资料。')
                    return
            except ValueError as exc:
                self.panel.message.setText(str(exc));return
            self.panel.message.setText('请先连接游戏并完成挂载，历史快照仍可查看');return
        self.job=asyncio.create_task(self.fetch(key))

    def _resume_search(self,_):
        key,self.pending_search=self.pending_search,None
        if key:self.request(key)

    async def fetch(self,key):
        self.panel.query.setEnabled(False);self.panel.message.setText('正在查询阴司…');session=self.state.installed
        self.panel.search_history.setEnabled(False)
        self.scanner.foreground_search=True
        try:
            await self.scanner.wait_operation()
            if self.state.closing or session!=self.state.installed:return
            known=self.scanner.db.find_bloodmoon_legion(key)
            lid=known['id'] if known else key
            data=self.panel.history.rows.get(lid)
            if not data and known:data=dict(known,members=[])
            if data:
                self.panel.show_data(data)
            try:
                preview=await (self.transport.legion_read(lid) if lid.isascii() and lid.isdecimal()
                               else self.transport.legion_scan_call('search',lid))
            except Exception as exc:
                if not data:raise
                LOG.info('阴司预览暂不可用，保留已同步名单：ID=%s，%s',lid,exc)
                preview=None
            if self.state.closing or session!=self.state.installed:return
            if preview:
                self.panel.accept(preview,searched=True)
                data=self.panel.history.rows[str(preview['id'])]
            elif data:
                self.panel.accept(data,searched=True,refreshed=False)
                data=self.panel.history.rows[lid]
            if not data:raise RuntimeError('未返回阴司信息')
            await self._refresh_bloodmoon_members(data,session)
            LOG.info('阴司透视查询完成：ID=%s，预览成员=%s',data['id'],len(data['members']))
        except Exception as exc:self.panel.message.setText(f'查询失败：{exc}；已保存快照仍可查看')
        finally:
            self.scanner.foreground_search=False
            self.panel.query.setEnabled(True)
            self.panel.search_history.setEnabled(True)

    async def _refresh_bloodmoon_members(self,data,session):
        db=self.scanner.db
        lid=str(data['id'])
        pending=[str(row['id']) for row in db.bloodmoon_members(lid) if row['needs_refresh']]
        if not hasattr(self.transport,'legion_scan_call'):return
        workers=db.workers()
        for offset in range(0,len(pending),workers):
            ids=pending[offset:offset+workers]
            self.panel.message.setText(f'正在补查血月成员资料 {offset}/{len(pending)}…')
            try:
                replies=await self.scanner.read_players(ids)
            except Exception as exc:
                LOG.warning('血月成员资料查询失败：阴司=%s，%s',lid,exc)
                break
            if self.state.closing or session!=self.state.installed:return
            for pid,reply in zip(ids,replies):
                if isinstance(reply,dict) and str(reply.get('id'))==pid and not reply.get('error') and 'value' in reply:
                    db.record(int(pid),reply['value'])
        await self._refresh_member_details(data,lid,session)
        if self.state.closing or session!=self.state.installed or self.panel.selected!=lid:return
        self.panel.show_data(self.panel.history.rows.get(lid) or data)
        remaining=sum(row['needs_refresh'] for row in db.bloodmoon_members(lid))
        if remaining:
            self.panel.message.setText(self.panel.message.text()+f'；仍有 {remaining} 人资料待补查。')

    async def _refresh_member_details(self,data,lid,session):
        db=self.scanner.db
        members={str(row['id']):row for row in data['members']}
        for row in db.bloodmoon_members(lid):
            members.setdefault(str(row['id']),{})
        today=datetime.now().date().isoformat()
        cached=db.player_details(members)
        preview_fresh=data.get('saved_at','')[:10]==today
        pending=[pid for pid,row in members.items() if pid.isascii() and pid.isdecimal() and int(pid)>=100000
                 and (not preview_fresh or any(row.get(key) in (None,'') for key in MEMBER_DETAIL_FIELDS)
                      or not (row.get('sName') or row.get('sId')))
                 and cached.get(pid,({},''))[1][:10]!=today]
        workers=db.workers()
        for offset in range(0,len(pending),workers):
            if self.state.closing or session!=self.state.installed:return
            ids=pending[offset:offset+workers]
            self.panel.message.setText(f'正在补查玩家个人详情 {offset}/{len(pending)}…')
            try:
                replies=await self.transport.legion_scan_call('player_details',ids)
                if not isinstance(replies,list) or len(replies)!=len(ids):
                    raise RuntimeError('玩家详情回执数量不匹配')
            except Exception as exc:
                LOG.warning('阴司成员详情查询失败：阴司=%s，%s',lid,exc)
                return
            if self.state.closing or session!=self.state.installed:return
            rows=[]
            for pid,reply in zip(ids,replies):
                if not isinstance(reply,dict) or str(reply.get('id'))!=pid or reply.get('error'):
                    continue
                value=reply.get('value')
                if isinstance(value,dict) and str(value.get('id'))==pid:
                    rows.append(value)
            db.save_player_details(rows)
    async def wait_operation(self):
        if self.job and not self.job.done():await asyncio.shield(self.job)
        await self.scanner.wait_operation()
    async def poll(self):
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'legion_read'):return
        if not self.panel.store.snapshot()['ui'].get('legion_poll', False):
            await self.scanner.poll()
            return
        if self.job and not self.job.done():return
        if self.scanner.job and not self.scanner.job.done():return
        if time.monotonic()<self.next_poll:
            await self.scanner.poll();return
        self.next_poll=time.monotonic()+2;session=self.state.installed
        if session!=self.seen_session:self.signature=None;self.seen_session=session
        try:
            data=await self.transport.legion_read()
            if session!=self.state.installed or self.state.closing:return
            if not data:self.signature=None;self.observed_id=None;return
            signature=json.dumps(data,ensure_ascii=False,sort_keys=True)
            if signature!=self.signature:
                self.panel.accept(data,show=self.observed_id!=str(data['id']) or self.panel.selected==str(data['id']));self.signature=signature;self.observed_id=str(data['id'])
        except Exception as exc:
            LOG.debug('阴司详情读取暂不可用：%s',exc)
        finally:
            await self.scanner.poll()
