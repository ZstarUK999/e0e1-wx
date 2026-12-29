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
from .legion_contrib import ContribStore,LegionContribPanel,game_today,shift
from .power_format import format_power
COLUMNS=[('id','玩家ID'),('name','名字'),('fightPower','战力（万）'),('personalInfluence','个人势力值（万）'),('maxFightPower','历史最高战力（万）'),('level','等级'),('sName','服务器'),('job','职位'),('isOnline','在线状态'),('lastOnlineTime','最后在线'),('joinTime','加入时间'),('contribDay','今日贡献'),('contribYesterday','昨日贡献'),('contrib','总贡献'),('passStageId','通关关卡ID'),('membershipSource','成员来源'),('membershipStatus','归属状态')]
MEMBER_POWER_FIELDS={'fightPower','personalInfluence','maxFightPower'}
MEMBER_DETAIL_FIELDS=MEMBER_POWER_FIELDS | {'name','level'}
MEMBER_STATUS_COLUMN=next(index for index,(key,_) in enumerate(COLUMNS) if key=='membershipStatus')
JOBS={0:'无',1:'阎君',2:'判官',3:'拘魂使',9:'成员'}

def csv_text(text):
    """表格文字转 CSV：占位符留空，可能被表格软件当公式执行的内容加引号。"""
    if text == '—':
        return ''
    if text.startswith(('\t', '\r', '\n')) or text.lstrip().startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠')):
        return "'" + text
    return text

def save_csv(path, rows):
    """写出 CSV，返回 (实际路径, 错误说明)；失败时不留半个文件。"""
    if not path.lower().endswith('.csv'):
        path += '.csv'
    with StringIO(newline='') as stream:
        csv.writer(stream).writerows(rows)
        content = stream.getvalue().encode('utf-8-sig')
    target = QSaveFile(path)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        return path, target.errorString()
    if target.write(content) != len(content):
        target.cancelWriting()
        return path, target.errorString()
    return path, '' if target.commit() else target.errorString()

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
        self.selector=QComboBox();self.selector.setEditable(False);self.selector.setMinimumWidth(260);top.addWidget(self.selector,1)
        self.query=QPushButton('打开本阴司并读取');top.addWidget(self.query)
        self.search_history=QPushButton('搜索历史');top.addWidget(self.search_history)
        self.search_history.clicked.connect(self._show_search_history)
        self.summary=QLabel('打开本阴司界面读取成员，下拉列表仅浏览本地快照');self.summary.setWordWrap(True);self.summary.setTextFormat(Qt.TextFormat.PlainText);layout.addWidget(self.summary)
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
        self.contrib=LegionContribPanel(ContribStore(store.path.with_name('legion_contrib.json')))
        self.tabs.addTab(self.contrib,'每日贡献')
        from .legion_scan import LegionScanPanel
        self.scan=LegionScanPanel(store.path.with_name('legion_scan.sqlite3'))
        # 区段扫描已永久停用：只保留它的阴司数据库给其他功能用，页面不再显示。
        self.scan.hide()
        from .legion_boss import LegionBossPanel
        self.boss=LegionBossPanel()
        self.tabs.addTab(self.boss,'跨服战场')
        from .legion_bloodmoon import LegionBloodmoonPanel
        self.bloodmoon=LegionBloodmoonPanel(store.path.with_name('legion_bloodmoon.json'),
                                          roster_lookup=lambda lid: self.history.rows.get(lid))
        self.tabs.addTab(self.bloodmoon,'血月统计')
        from .legion_bargain import LegionBargainPanel
        self.bargain=LegionBargainPanel()
        self.tabs.addTab(self.bargain,'砍一刀盘点')
        self.query.clicked.connect(self._request);self.selector.activated.connect(self._choose)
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
        if key in self.history.rows:self.show_data(self.history.rows[key]);self.message.setText('已显示本地快照')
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
            self.message.setText("已显示本地历史，不会请求其他阴司")

        results.itemDoubleClicked.connect(open_result)
        dialog.open()

    def _request(self):
        self.requested.emit('own')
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
        if data.get('own') and refreshed:
            try:self.contrib.store.record(data)
            except OSError as exc:LOG.warning('每日贡献保存失败：%s',exc)
        if show:self.show_data(row)
        elif self.selected==str(row['id']):self.contrib.show_legion(self.selected)
        if self.bloodmoon.raw_data and str(row['id'])==str(self.bloodmoon.raw_data['legionId']):
            self.bloodmoon.refresh_attendance()
    def show_data(self,data):
        self.selected=str(data['id']);index=self.selector.findData(self.selected)
        self.selector.blockSignals(True)
        if index>=0:self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
        self.summary.setText(f"{data.get('name','未知阴司')} · ID {self.selected} · 等级 {data.get('level','—')} · {data.get('sName') or data.get('serverId','—')}\n阎君：{data.get('leaderName','—')} · 人数 {data.get('memberNum',len(data['members']))}/{data.get('memberNumMax','—')} · 总战力 {format_power(data.get('fightPower'))}\n公告：{data.get('notice') or '无'}")
        synced=[] if data.get('own') else self.scan.db.bloodmoon_members(self.selected)
        members={str(row['id']):dict(row,membershipSource='本阴司界面' if data.get('own') else '阴司预览',membershipStatus='在阴司') for row in data['members']}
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
        for pid,(details,_) in ({} if data.get('own') else self.scan.db.player_details(members)).items():
            row=members[pid]
            for key,value in details.items():
                if row.get(key) in (None,''):
                    row[key]=value
        self.contrib.show_legion(self.selected)
        yesterday=shift(game_today(),-1)
        for pid,row in members.items():
            value,final,_=self.contrib.store.daily(self.selected,pid,yesterday)
            if final:row['contribYesterday']=value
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
        path, error = save_csv(path, [[label for _, label in COLUMNS], *(
            [csv_text(self.table.item(row, column).text()) for column in range(len(COLUMNS))] for row in rows)])
        if error:
            self.message.setText(f'导出失败：{error}')
            return
        self.message.setText(f'已导出 {len(rows)} 位成员：{path}')


class LegionFeature:
    def __init__(self,transport,state,panel,*,busy=lambda:False):
        self.busy=busy
        self.transport,self.state,self.panel=transport,state,panel;self.next_poll=0;self.signature=None;self.seen_session=None;self.observed_id=None;self.job=None
        self.pending_search=None
        self.roster_checked=None
        panel.requested.connect(self.request)
        panel.boss.requested.connect(self.request_boss)
        panel.bloodmoon.requested.connect(self.request_bloodmoon)
        panel.bargain.requested.connect(self.request_bargain)
        from .legion_scan import LegionScanner
        self.scanner=LegionScanner(transport,state,panel.scan)
    def request_bloodmoon(self,op,args):
        panel=self.panel.bloodmoon
        if (op=='roster' or args.get('open_view')) and self.busy():
            panel.message.setText('自动操作中，请结束后再打开游戏页面');return
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'season_insight'):
            panel.message.setText('请先连接游戏并完成挂载');return
        if self.job and not self.job.done():
            panel.message.setText('阴司查询正在进行，请稍后重试');return
        self.job=asyncio.create_task(self.fetch_bloodmoon(op,args))

    def _platform(self):
        return getattr(self.transport,'platform_name',None) or getattr(self.transport,'channel',None) or 'wechat'

    def _accept_own(self, data, **kwargs):
        self.panel.accept(dict(data,roster_platform=self._platform()), **kwargs)

    async def _ensure_bloodmoon_roster(self, session):
        panel=self.panel.bloodmoon
        if not panel.raw_data:
            return
        if panel.roster():
            self.roster_checked=(session,panel.account,datetime.now().date())
            return
        if self.busy():
            panel.message.setText('自动操作中，暂不打开阴司界面。结束后点击“查看统计”核对出勤。')
            return
        if not hasattr(self.transport,'legion_read'):
            panel.message.setText('无法读取当天阴司名单，仅显示战绩。')
            return
        self.roster_checked=(session,panel.account,datetime.now().date())
        panel.message.setText('正在通过游戏阴司界面读取当天成员名单…')
        panel.busy(True)
        try:
            from .legion_bloodmoon import today_roster
            account=panel.account
            lid=str(panel.raw_data['legionId'])
            if account and not account.startswith(self._platform()+':'):
                raise RuntimeError('当前平台与战绩不符，请刷新血月战场列表')
            data=await self.transport.legion_read('own')
            if self.state.closing or session!=self.state.installed or account!=panel.account:
                return
            if not data or not today_roster(dict(data,saved_at=datetime.now().isoformat()),lid,account):
                raise RuntimeError('本阴司名单不完整或阴司已切换')
            self._accept_own(data)
        except Exception as exc:
            if session==self.state.installed and not self.state.closing:
                panel.message.setText(f'成员名单未更新，暂不判定缺席：{exc}。点击“查看统计”重试。')
                LOG.warning('血月统计核对阴司名单失败：%s',exc)

    async def fetch_bloodmoon(self,op,args):
        panel=self.panel.bloodmoon;panel.busy(True);panel.message.setText('正在读取血月战场数据…');session=self.state.installed
        try:
            await self.scanner.wait_operation()
            if self.state.closing or session!=self.state.installed:return
            platform=self._platform()
            if op=='roster':
                if panel.raw_data and args.get('cacheAccount')==panel.account and args.get('warId')==panel.raw_data['warId']:
                    await self._ensure_bloodmoon_roster(session)
                return
            if op=='statistics':
                history=await self.transport.season_insight('history',{})
                if self.state.closing or session!=self.state.installed:return
                account=platform+':'+history.get('account','unknown')
                if args.get('cacheAccount') and args['cacheAccount']!=account:
                    raise RuntimeError('当前角色或阴司已切换，请刷新血月战场列表')
            if args.get('open_view'):
                await self.transport.season_insight('open_view',dict(view=op,bTimeId=args.get('bTimeId')))
                if self.state.closing or session!=self.state.installed:return
            data=await self.transport.season_insight(op,{k:v for k,v in args.items() if k!='cacheAccount'})
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('未返回血月统计数据')
            if op=='history':
                panel.accept_history(dict(data,account=platform+':'+data.get('account','unknown')))
            else:
                if data.get('account') and history.get('account') and data['account']!=history['account']:
                    raise RuntimeError('当前角色或阴司已切换，请刷新血月战场列表')
                panel.accept(dict(data,cacheAccount=account))
            await self._ensure_bloodmoon_roster(session)
        except Exception as exc:
            panel.message.setText(f'读取失败：{exc}；已有结果为上次查询快照')
            LOG.warning('血月统计读取失败：%s',exc)
        finally:panel.busy(False)
    def request_bargain(self, *, passive=False):
        """砍一刀盘点：只整理钩子已截获的回包，不发请求、不打开页面，所以自动操作中也可以读。返回是否已开始读取。"""
        panel=self.panel.bargain
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'legion_bargain_read'):
            if not passive:panel.message.setText('请先连接游戏并完成挂载')
            return False
        if self.job and not self.job.done():
            if not passive:panel.message.setText('阴司查询正在进行，请稍后重试')
            return False
        self.job=asyncio.create_task(self.fetch_bargain(passive=passive))
        return True

    def _bargain_roster(self,data):
        """成员名单：优先用截获的阴司大厅回包，否则用本地保存的本阴司快照。"""
        if data.get('members'):
            return data['members'],''
        saved=self.panel.history.rows.get(str(data.get('legionId')))
        if saved and saved.get('own') and saved.get('members'):
            return saved['members'],f"没截获到阴司大厅回包，成员来自 {str(saved.get('saved_at') or '').replace('T',' ')} 的本地快照"
        return [],'没有本阴司成员名单'

    async def fetch_bargain(self, *, passive=False):
        panel=self.panel.bargain;panel.refresh.setEnabled(False);session=self.state.installed
        try:
            data=await self.transport.legion_bargain_read()
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('未返回砍一刀数据')
            members,note=self._bargain_roster(data)
            panel.accept(data,members,roster_note=note)
            if data.get('ready'):
                LOG.info('砍一刀盘点：成员 %s，已砍记录 %s',len(members),len(data.get('records') or []))
        except Exception as exc:
            if not passive:panel.message.setText(f'读取失败：{exc}')
            LOG.warning('砍一刀盘点读取失败：%s',exc)
        finally:panel.refresh.setEnabled(True)

    def request_boss(self, *, passive=False):
        if not passive and self.busy():
            self.panel.boss.message.setText('自动操作中，请结束后再打开游戏页面');return
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'legion_boss_read'):
            self.panel.boss.message.setText('请先连接游戏并完成挂载');return
        if self.job and not self.job.done():
            self.panel.boss.message.setText('阴司查询正在进行，请稍后刷新');return
        self.job=asyncio.create_task(self.fetch_boss(passive=passive))
    async def fetch_boss(self, *, passive=False):
        panel=self.panel.boss;panel.refresh.setEnabled(False);panel.message.setText('正在整理游戏里已打开过的跨服战场排名、贡献和日志…');session=self.state.installed
        try:
            await self.scanner.wait_operation()
            if self.state.closing or session!=self.state.installed:return
            if not passive and hasattr(self.transport,'season_insight'):
                await self.transport.season_insight('open_view',{'view':'boss'})
                if self.state.closing or session!=self.state.installed:return
            data=await self.transport.legion_boss_read()
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('未返回跨服 Boss 数据')
            panel.accept(data)
            if passive:return
            LOG.info('跨服 Boss 参与情况查询完成：阴司=%s，成员=%s，排名=%s',data['legionId'],len(data['members']),len(data['ranks']))
            LOG.info('跨服战场成员战报：已读取%s/%s条，分页完整=%s，胜负完整=%s',
                     len(data.get('logs',[])),data.get('logTotal'),data.get('logComplete'),data.get('logResultsComplete'))
        except Exception as exc:
            panel.message.setText(f'查询失败：{exc}；已有结果为上次查询快照')
            LOG.warning('跨服战场 Boss 参与情况查询失败：%s',exc)
        finally:panel.refresh.setEnabled(True)
    def request(self,key):
        if self.state.closing:return
        if self.busy():
            self.panel.message.setText("自动操作中，请结束后再打开本阴司");return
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
            if self.busy():raise RuntimeError('自动操作中，未打开阴司界面')
            data=await self.transport.legion_read('own')
            if self.state.closing or session!=self.state.installed:return
            if not data:raise RuntimeError('本阴司成员尚未同步，请进入阴司界面后重试')
            self._accept_own(data,searched=True)
        except Exception as exc:self.panel.message.setText(f'查询失败：{exc}；已保存快照仍可查看')
        finally:
            self.scanner.foreground_search=False
            self.panel.query.setEnabled(True)
            self.panel.search_history.setEnabled(True)

    async def wait_operation(self):
        if self.job and not self.job.done():await asyncio.shield(self.job)
        await self.scanner.wait_operation()
    async def poll(self):
        if not self.state.installed or self.state.closing or not hasattr(self.transport,'legion_read'):return
        # 跨天或重新挂载时，只在统计页正被查看时检查一次。失败后不循环打开游戏页面。
        panel=self.panel.bloodmoon
        if panel.isVisible() and panel.raw_data and not (self.job and not self.job.done()):
            check=(self.state.installed,panel.account,datetime.now().date())
            if self.roster_checked!=check and not self.busy():
                self.roster_checked=check
                panel.ensure_roster()
                if self.job and not self.job.done():return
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
                self._accept_own(data,show=self.observed_id!=str(data['id']) or self.panel.selected==str(data['id']));self.signature=signature;self.observed_id=str(data['id'])
        except Exception as exc:
            LOG.debug('阴司详情读取暂不可用：%s',exc)
        finally:
            await self.scanner.poll()
