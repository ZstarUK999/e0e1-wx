"""微信和抖音斗法模拟器。"""

import asyncio
import hashlib
import json
import logging
import time
import secrets
import sqlite3
from contextlib import closing
import uuid
from datetime import datetime

from pathlib import Path
from PySide6.QtCore import QIODevice, QSaveFile, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QInputDialog, QMessageBox, QPushButton,
    QSpinBox, QVBoxLayout, QWidget, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QDialog, QPlainTextEdit,
)


from .duel_editor import Side, button, spin, streak_text, summarize, summarize_streak
from .transport import CommandPending


def replay_frame_lag(rows):
    """Only reuse a measured offset if it was constant throughout the capture."""
    offsets = set()
    for row in rows:
        if len(row) < 7 or not all(isinstance(v, int) for v in row[5:7]):
            return 0
        offsets.add(row[5] - row[6])
    if len(offsets) != 1:
        return 0
    lag = offsets.pop()
    return lag if abs(lag) <= 32 else 0


def replay_check(record, result):
    expected = record.get('rows') or []
    if not expected:
        return '旧快照无逐秒记录，仅可查看复现比分'
    actual = result.get('rows') or []
    for sec, (old, new) in enumerate(zip(expected, actual), 1):
        if old[:5] != new[:5]:
            return f'第 {sec} 秒首次偏离，实战 {old[1]:.2f} 比 {old[2]:.2f}，复现 {new[1]:.2f} 比 {new[2]:.2f}'
    if len(expected) != len(actual):
        return f'计分次数不同，实战 {len(expected)} 次，复现 {len(actual)} 次'
    if record['win'] != result['win']:
        return '比分一致，但胜负不同'
    return f'已核对 {len(expected)} 秒，双方逐秒比分、累计伤害及胜负一致'


def snapshot_name(record):
    name = record.get('name')
    if not name:
        name = json.loads(record['snapshot'])['rightTeam'].get('name')
    return str(name or '').strip()


def save_snapshot(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, ensure_ascii=False, allow_nan=False).encode('utf-8')
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if output.write(data) != len(data) or not output.commit():
        raise OSError(output.errorString())


# 好友详情在这段时间内读过就不再重复请求；更早的可能已换阵。
PROFILE_FRESH_MS = 10 * 60 * 1000
# 进度查询遇到命令文件被占用时最多连续跳过的次数（每次本身已重试约 2 秒）。
STATUS_LOCK_RETRIES = 10


LOG = logging.getLogger('plugin_manager.friend_simulation')
TIMING_STEPS = [('build', '搭战场'), ('ready', '等入场'), ('forward', '快进战斗'), ('cleanup', '清理'),
                ('prepare', '准备数据'), ('idle', '让出主线程')]


def timing_text(timing):
    """批量模拟的分段计时（游戏内毫秒累计值）转成一行说明；没有数据时返回空串。"""
    rounds = timing.get('rounds') if isinstance(timing, dict) else 0
    if not rounds:
        return ''
    measured = sum(timing.get(key, 0) for key, _ in TIMING_STEPS)
    parts = [f'{label} {timing.get(key, 0) / rounds / 1000:.2f}' for key, label in TIMING_STEPS
             if timing.get(key, 0) / rounds >= 5]
    text = f'每局约 {measured / rounds / 1000:.2f} 秒（' + ' · '.join(parts) + '）'
    text += f"，最慢一局 {timing.get('slowest', 0) / 1000:.2f} 秒"
    if timing.get('load', 0) >= 50:
        text += f"，加载模块共 {timing['load'] / 1000:.2f} 秒"
    return text


def sync_pet_profiles(folder, updates):
    path = folder / 'profiles' / 'pets.json'
    profiles = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    newer = {uid:p for uid,p in updates.items() if uid.isdecimal() and p.get('target') == uid
             and p['at'] > profiles.get(uid,{}).get('at',0)}
    if newer:
        profiles.update(newer)
        save_snapshot(path, profiles)
    return profiles


class FriendSimulationPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.transport = self.state = None
        self.role = self.record = self.task = None
        self.version = ''
        self.refresh_pending = False
        self.open_pending = False
        layout = QVBoxLayout(self)
        self.plans = {}
        self.data = None
        self.stop_requested = False
        title = QLabel('斗法模拟器')
        title.setObjectName('panelTitle')
        title.setStyleSheet('font-size: 17px; font-weight: 600;')
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        self.opponent = QComboBox()
        self.opponent.addItems(['自己 vs 自己', '自己 vs 好友', '好友 vs 好友'])
        self.mode = QComboBox()
        for label, key in [('斗法','arena'), ('血月','season'), ('好友切磋','goodFriend')]:
            self.mode.addItem(label, key)
        header.addWidget(QLabel('对手'))
        header.addWidget(self.opponent)
        header.addSpacing(12)
        header.addWidget(QLabel('规则'))
        header.addWidget(self.mode)
        layout.addLayout(header)
        self.pair_records = {}
        self.profiles = {}
        self.previous_left = None
        self.pickers = {}
        self.pair_bar = QWidget()
        pair_row = QHBoxLayout(self.pair_bar)
        pair_row.setContentsMargins(0,0,0,0)
        for key, label in [('left','好友 A'),('right','好友 B')]:
            picker = QComboBox()
            picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            picker.setPlaceholderText('请选择切磋快照')
            picker.currentIndexChanged.connect(lambda _: self.request('pair'))
            pair_row.addWidget(QLabel(label))
            pair_row.addWidget(picker,1)
            self.pickers[key] = picker
        self.pair_bar.hide()
        layout.addWidget(self.pair_bar)
        self.source_bar = QWidget()
        row = QHBoxLayout(self.source_bar)
        row.setContentsMargins(0,0,0,0)
        self.friend_names = {}
        self.friends = QComboBox()
        self.friends.setMinimumContentsLength(10)
        self.friends.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(QLabel('切磋快照'))
        row.addWidget(self.friends,1)
        self.capture = button(row,'发起切磋',lambda:self.request('capture'))
        self.replay=button(row,'复现实战',lambda:self.request('replay'))
        self.replay.setToolTip('只用原阵容、原规则和原种子复现一次，忽略编辑后的设置')
        layout.addWidget(self.source_bar)
        self.original=QLabel()
        self.original.setWordWrap(True)
        layout.addWidget(self.original)
        row=QHBoxLayout()
        row.addWidget(QLabel('已存方案'))
        self.saved=QComboBox()
        self.saved.setMinimumContentsLength(6)
        self.saved.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.saved.setPlaceholderText('暂无方案')
        self.saved.setMaximumWidth(320)
        row.addWidget(self.saved,1)
        self.remove=button(row,'删除方案',self.remove_plan)
        row.addStretch()
        note=QLabel('勾选即封禁该侧天书  ·  ● 已修改')
        note.setToolTip('双击编辑养成。自己 vs 好友时，对方仅可设置封禁和血月耐力。特殊皮肤与轮回联动尚未完整验证。')
        row.addWidget(note)
        layout.addLayout(row)
        sides=QHBoxLayout()
        self.inputs={}
        self.bars={}
        for key,label in [('left','我方 A'),('right','对方 B')]:
            group=QGroupBox(label)
            if key == 'right':
                self.opponent_group = group
            else:
                self.left_group = group
            col=QVBoxLayout(group)
            side=Side()
            self.inputs[key]=side
            col.addWidget(side)
            buttons=QWidget()
            self.bars[key]=buttons
            bar=QHBoxLayout(buttons)
            bar.setContentsMargins(0,0,0,0)
            button(bar,'加载',lambda checked=False,s=side:self.load_plan(s))
            button(bar,'保存',lambda checked=False,s=side:self.save_plan(s))
            button(bar,'重置',lambda checked=False,s=side:s.load(s.data,{}))
            col.addWidget(buttons)
            for control in (*side.tools.findChildren(QPushButton), *buttons.findChildren(QPushButton), side.clear_bans):
                control.setProperty('size','sm')
            group.setMaximumHeight(460)
            sides.addWidget(group,1)
        layout.addLayout(sides, 3)
        actions=QHBoxLayout()
        self.count=QSpinBox()
        self.count.setRange(1,500)
        self.count.setSuffix(' 次')
        self.count.setFixedWidth(130)
        actions.addWidget(QLabel('模拟次数'))
        actions.addWidget(self.count)
        self.preset=QComboBox()
        self.preset.addItems(['常用次数','1','10','50','100','500'])
        self.preset.activated.connect(lambda i:self.count.setValue(int(self.preset.itemText(i))) if i else None)
        self.preset.activated.connect(lambda:self.preset.setCurrentIndex(0))
        actions.addWidget(self.preset)
        self.streak = QCheckBox('血月连战')
        self.streak.setToolTip('双方反复对打，打到两方都输过算一轮。\n'
                               '胜者带着剩余生命和下降后的耐力打下一场，败者满血、100 耐力复活。\n'
                               '上方的血月耐力只用于每轮第一场。')
        self.streak.toggled.connect(self.show_energy)
        actions.addWidget(self.streak)
        self.streak_costs = QWidget()
        cost_row = QHBoxLayout(self.streak_costs)
        cost_row.setContentsMargins(0,0,0,0)
        self.costs = []
        for label in 'AB':
            cost = spin(5, 20)
            cost.setPrefix(f'{label} 每场耐力 -')
            cost.setToolTip('每打一场扣多少耐力。血月录制中一般扣 5，对手带火魂幡时一般扣 6。')
            cost_row.addWidget(cost)
            self.costs.append(cost)
        actions.addWidget(self.streak_costs)
        actions.addStretch()
        self.damage = None
        self.damage_path = None
        self.open_damage = button(actions,'本局伤害分析',lambda:self.open_damage_report(self.damage_path))
        self.open_damage.hide()
        self.stop=button(actions,'停止',self.cancel)
        self.compare=button(actions,'对比已存方案',lambda:self.request('compare'))
        self.simulate=button(actions,'开始模拟',lambda:self.request('simulate'))
        self.simulate.setProperty('variant', 'primary')
        self.simulate.setToolTip('单次模拟自动生成双方 PVP 伤害分析，多次模拟仅统计结果。')
        layout.addLayout(actions)
        self.message=QLabel('进入本页会自动打开游戏好友列表。发起切磋会使用当前布阵并正常结算。')
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.results=QListWidget()
        self.results.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.summary = QTableWidget(0, 8)
        self.summary.setHorizontalHeaderLabels(['方案与对手', '耐力 A/B', '局数', '胜率', '优势分', '净胜分', '胜局均时', '负局均时'])
        self.summary.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.summary.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.summary.setAlternatingRowColors(True)
        self.summary.verticalHeader().hide()
        table_header = self.summary.horizontalHeader()
        table_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        table_header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.output = QTabWidget()
        self.output.addTab(self.summary, '模拟结果')
        self.output.addTab(self.results, '对局记录')
        self.streak_table = QTableWidget(0, 7)
        self.streak_table.setHorizontalHeaderLabels(['方案与对手', '连战方', '第几场', '场数', '胜率', '开局耐力', '开局生命'])
        self.streak_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.streak_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.streak_table.setAlternatingRowColors(True)
        self.streak_table.verticalHeader().hide()
        streak_header = self.streak_table.horizontalHeader()
        streak_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        streak_header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.output.addTab(self.streak_table, '连战统计')
        self.history = QListWidget()
        self.history.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.history.itemDoubleClicked.connect(self.history_detail)
        self.output.addTab(self.history, '双方历史')
        self.output.currentChanged.connect(self.refresh_history)
        self.output.setMinimumHeight(115)
        layout.addWidget(self.output, 1)
        self.friends.currentIndexChanged.connect(lambda _:self.request('select'))
        self.opponent.currentIndexChanged.connect(self.switch_side)
        self.mode.currentIndexChanged.connect(self.show_energy)
        self.controls(False)

    def matchup(self, replay=False):
        if replay or self.opponent.currentIndex()==1:
            return (self.role, self.friends.currentData()), ('自己', self.friend_name())
        if self.is_pair():
            keys = ('left','right')
            return tuple(self.pickers[k].currentData() for k in keys), tuple(self.pair_name(k) for k in keys)
        return (self.role,self.role), ('自己','自己')

    def history_db(self):
        path = self.snapshot_dir / self.role / 'history.sqlite3'
        path.parent.mkdir(parents=True,exist_ok=True)
        db = sqlite3.connect(path)
        db.execute('CREATE TABLE IF NOT EXISTS duels (id INTEGER PRIMARY KEY, pair TEXT, title TEXT, detail TEXT)')
        db.execute('CREATE INDEX IF NOT EXISTS by_pair ON duels(pair,id)')
        return db

    def save_history(self, name, rounds, rules, params):
        if not getattr(self, 'snapshot_dir', None) or not self.role:
            return
        replay = params.get('replaySeed',False)
        ids,names = self.matchup(replay)
        if not all(ids):
            return
        stats = summarize(rounds,rules)
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        descriptions, configs = [], []
        for i,key in enumerate(('left','right')):
            side = self.inputs[key]
            plan = params[key]
            editable = not replay and (i==0 or params['mirror'] or self.is_pair())
            pets = []
            if editable:
                for slot, base in enumerate(side.data['slots']):
                    if not base:
                        continue
                    edit = plan.get('pets',{}).get(str(slot),{})
                    pet = side.catalog['pets'][edit.get('id',base['id'])]
                    source = (pet.get('own') if edit.get('uid') else None) or base
                    label = '阵眼' if slot==0 else '连携' if base.get('link') or (
                        not side.data['complete'] and slot) else f'阵脚{slot}'
                    pets.append((label,pet['name'],edit.get('level',source['level']),
                                 edit.get('rank',source['rank'] if pet['ranked'] else 0)))
            core = '+'.join(n for pos,n,_,_ in pets if pos in ('阵眼','连携'))
            descriptions.append(names[i] + (f'（{core}）' if core else ''))
            record = self.pair_records[key] if self.is_pair() else self.record
            configs.append(dict(id=ids[i],name=names[i],saved=record.get('saved'),pets=pets,plan=plan,
                                books=[side.catalog['books'].get(k,{}).get('name',str(k)) for k in plan.get('banned',[])]))
        title = (f"{stamp}  {name}  {' vs '.join(descriptions)}  {len(rounds)}局  "
                 f"{'连战 ' + str(len({r['set'] for r in rounds})) + '轮  ' if params.get('streak') else ''}"
                 f"胜率 {stats['rate']:.1f}%  净胜 {stats['margin']:+.1f}  优势 {stats['grade']:+.1f}")
        detail = dict(sides=configs,mode=params['mode'],seed=params.get('seed'),rules=rules,summary=stats,
                      rounds=rounds,replay=replay,streak=params.get('streak'),damageReport=params.get('damageReport'))
        with closing(self.history_db()) as db, db:
            db.execute('INSERT INTO duels(pair,title,detail) VALUES(?,?,?)',
                       ('/'.join(sorted(ids)),title,json.dumps(detail,ensure_ascii=False)))

    def refresh_history(self):
        if self.output.currentWidget()!=self.history:
            return
        self.history.clear()
        ids,_ = self.matchup()
        if not all(ids) or not getattr(self,'snapshot_dir',None):
            return
        try:
            with closing(self.history_db()) as db:
                for row,title in db.execute('SELECT id,title FROM duels WHERE pair=? ORDER BY id DESC',
                                            ('/'.join(sorted(ids)),)):
                    item = QListWidgetItem(title,self.history)
                    item.setData(Qt.UserRole,row)
                    item.setToolTip(title+' · 双击查看双方配置及逐局比分')
            if not self.history.count():
                self.history.addItem('这两位玩家暂时没有模拟记录。完成模拟后自动保存。')
        except (OSError,sqlite3.Error) as exc:
            self.message.setText(f'读取模拟历史失败：{exc}')

    def history_detail(self,item):
        if not item.data(Qt.UserRole):
            return
        try:
            with closing(self.history_db()) as db:
                row = db.execute('SELECT detail FROM duels WHERE id=?',(item.data(Qt.UserRole),)).fetchone()
            if not row:
                return
            data = json.loads(row[0])
        except (OSError,ValueError,sqlite3.Error) as exc:
            self.message.setText(f'读取模拟详情失败：{exc}')
            return
        lines = [item.text(), '胜率和净胜分均以当时的 A 方为准']
        for label,s in zip('AB',data['sides']):
            lines += ['', f"{label}  {s['name']} · {s['id']}    快照 {s['saved'] or '未知'}"]
            lines.extend(f'{pos}  {pet}  Lv.{lv} · {rank}阶' for pos,pet,lv,rank in s['pets'])
            if data['mode']=='season':
                lines.append(f"耐力 {s['plan'].get('energy',100)}")
            lines.append('封禁  '+('、'.join(s['books']) or '按游戏规则'))
            if s['plan']:
                lines.append('修改项  '+json.dumps(s['plan'],ensure_ascii=False))
        if data.get('streak'):
            costs = data['streak']['cost']
            lines += ['', f'血月连战  每场耐力 A -{costs[0]} / B -{costs[1]}', streak_text(summarize_streak(data['rounds']))]
        lines += ['', '逐局比分    A / B']
        for i,r in enumerate(data['rounds'],1):
            a,b = r['scores']
            line = f"第 {i} 局    {a:.1f} / {b:.1f}    {r['seconds']:.2f} 秒"
            lines.append(line + (self.streak_round(r) if data.get('streak') else ''))
        dialog = QDialog(self)
        dialog.setWindowTitle('斗法历史详情')
        dialog.resize(800,580)
        text = QPlainTextEdit('\n'.join(lines))
        text.setReadOnly(True)
        layout = QVBoxLayout(dialog)
        layout.addWidget(text)
        if data.get('damageReport'):
            button(layout,'打开本局 PVP 伤害分析',lambda:self.open_damage_report(data['damageReport']))
        dialog.exec()

    @staticmethod
    def streak_round(row):
        sides = [f"{label} 耐力 {energy} 生命 {100*start/full:.0f}%" for label, energy, start, full in
                 zip('AB', row['energy'], row['start'], row['max'])]
        return f"    第 {row['set']+1} 轮    " + ' / '.join(sides)

    def open_damage_report(self, filename):
        from .features.damage import REPORT_DIR
        path = REPORT_DIR / Path(filename).name
        if path.suffix!='.html' or not path.is_file():
            QMessageBox.information(self,'伤害分析','本局报告文件已移动或删除。')
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            QMessageBox.information(self,'伤害分析',f'请手动打开 {path}')

    def friend_name(self):
        target = self.friends.currentData()
        return self.friend_names.get(target) or target or ''

    def is_pair(self):
        return self.opponent.currentIndex() == 2

    def refresh_pair_choices(self, files):
        for key, picker in self.pickers.items():
            previous = picker.currentData()
            picker.blockSignals(True)
            picker.clear()
            for file in files:
                if file.stem.isdecimal():
                    name = self.friend_names.get(file.stem) or '好友'
                    picker.addItem(f'{name} · {file.stem}', file.stem)
            selected = picker.findData(previous)
            if selected < 0 and picker.count():
                selected = 0
                if key == 'right' and picker.itemData(0) == self.pickers['left'].currentData():
                    selected = 1 if picker.count() > 1 else 0
            picker.setCurrentIndex(selected)
            picker.blockSignals(False)

    def pair_name(self, key):
        uid = self.pickers[key].currentData()
        return self.friend_names.get(uid) or uid or '未选择'

    async def select_pair(self, rpc):
        self.update_opponent_title()
        self.original.setText('在游戏内打开好友详情可同步鬼仆配置。仅阵容匹配时使用阵法和生辰八字。')
        selected = [picker.currentData() for picker in self.pickers.values()]
        if not all(selected):
            self.clear_results()
            self.message.setText('请为 A、B 选择好友，可选同一人。缺少快照时，请切回「自己 vs 好友」采集。')
            for key in self.pickers:
                if self.pair_records.get(key, {}).get('target') != self.pickers[key].currentData():
                    self.pair_records.pop(key, None)
                    self.inputs[key].load(None,{})
            return
        details = []
        for key, picker in self.pickers.items():
            target = picker.currentData()
            path = self.snapshot_dir / self.role / (target + '.json')
            old = self.pair_records.get(key)
            side = self.inputs[key]
            profile = self.profiles.get(target)
            plan = {}
            label = 'A' if key == 'left' else 'B'
            if old and old['target'] == target and old['modified'] == path.stat().st_mtime_ns:
                if old['profile'] == profile:
                    details.append(old['detail'])
                    continue
                plan = side.options()
                if plan.get('pets'):
                    details.append(label + ' 已收到新资料，重置该侧后重新选择以更新')
                    continue
            self.clear_results()
            self.pair_records.pop(key, None)
            self.inputs[key].load(None,{})
            modified = path.stat().st_mtime_ns
            record = json.loads(path.read_text(encoding='utf-8'))
            data = await rpc('inspectFriend',role=self.role,target=target,snapshot=record['snapshot'],profile=profile)
            side.load(data,plan)
            if data['complete']:
                detail = f"{label} 阵法 Lv.{data['formationLevel']} · 已匹配生辰八字"
            else:
                reason = '详情与快照不符' if profile else '请在游戏内查看好友详情'
                detail = f'{label} {reason}，仅计阵眼固定成长'
            details.append(detail)
            self.pair_records[key] = dict(target=target, modified=modified, snapshot=record['snapshot'],
                                          profile=profile,detail=detail,saved=record['saved'])
        self.original.setText('  ｜  '.join(details))
        if selected[0] == selected[1]:
            self.message.setText('同一好友 · A、B 独立编辑。切换到「鬼仆」后双击阵位修改，结果以 A 为准。')
            return
        self.message.setText('本地对战 · A 快照 ' + self.pair_records['left']['saved'] +
                             ' · B 快照 ' + self.pair_records['right']['saved'] + ' · 结果以 A 为准')

    def update_opponent_title(self):
        if self.is_pair():
            self.left_group.setTitle('好友 A · ' + self.pair_name('left').replace('&', '&&'))
            self.opponent_group.setTitle('好友 B · ' + self.pair_name('right').replace('&', '&&'))
            return
        self.left_group.setTitle('我方 A')
        name = self.friend_name() if self.opponent.currentIndex() else ''
        self.opponent_group.setTitle('对方 B · ' + name.replace('&', '&&') if name else '对方 B')

    def switch_side(self):
        self.source_bar.setVisible(not self.is_pair())
        self.pair_bar.setVisible(self.is_pair())
        if self.is_pair():
            self.previous_left = self.inputs['left'].options()
            self.previous_text = self.original.text()
            self.request('pair')
            return
        if self.previous_left is not None:
            self.inputs['left'].load(self.data,self.previous_left)
            self.previous_left = None
            self.pair_records.clear()
            self.original.setText(self.previous_text)
            self.message.setText('已恢复自己的方案')
        self.update_opponent_title()
        self.inputs['right'].load(self.data,{},bool(self.opponent.currentIndex()))
        self.clear_results()
        self.show_energy()
        self.controls(False)

    def clear_results(self):
        self.open_damage.hide()
        self.results.clear()
        self.summary.setRowCount(0)
        self.streak_table.setRowCount(0)
        self.output.setCurrentIndex(0)

    def show_energy(self):
        for key,side in self.inputs.items():
            side.energy.setVisible(self.mode.currentData()=='season')
            self.bars[key].setVisible(not side.readonly)
        season = self.mode.currentData()=='season'
        self.streak.setVisible(season)
        self.streak_costs.setVisible(season and self.streak.isChecked())
        self.count.setSuffix(' 轮' if self.streak_active() else ' 次')

    def streak_active(self):
        return self.mode.currentData()=='season' and self.streak.isChecked()

    def report_streak(self, name, stats):
        rows = [(label, bout) for label, side in zip('AB', stats['sides']) for bout in side['bouts']]
        for position, (label, bout) in enumerate(rows):
            self.streak_table.insertRow(position)
            values = [name, label, f"第 {bout['number']} 场", str(bout['count']), f"{bout['rate']:.1f}%",
                      f"{bout['energy']:.0f}", f"{bout['hp']:.0f}%"]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column:
                    cell.setTextAlignment(Qt.AlignCenter)
                self.streak_table.setItem(position, column, cell)
        self.streak_table.scrollToTop()
        self.output.setCurrentWidget(self.streak_table)

    def refresh_plans(self):
        self.saved.clear()
        self.saved.addItems(list(self.plans))
        self.controls(False)

    def write_plans(self, plans):
        try:
            save_snapshot(self.plan_path,plans)
            self.plans=plans
            self.refresh_plans()
        except OSError as exc:
            self.message.setText(str(exc))

    def save_plan(self, side):
        name,ok=QInputDialog.getText(self,'保存本角色的修改项','方案名称')
        name=name.strip()
        if not ok or not name:
            return
        if name in self.plans and QMessageBox.question(self,'保存方案','覆盖已有同名方案？')!=QMessageBox.Yes:
            return
        self.write_plans({**self.plans,name:side.options()})
        self.saved.setCurrentText(name)

    def plan_compatible(self, side, plan):
        if not self.is_pair():
            return True
        for slot, edit in plan.get('pets', {}).items():
            base = side.data['slots'][int(slot)]
            if not base or edit.get('uid') or (not side.data['complete'] and int(slot) and
                                               edit.get('level',base['level']) != base['level']):
                return False
        return True

    def load_plan(self,side):
        if self.saved.currentText() not in self.plans:
            return
        try:
            plan = self.plans[self.saved.currentText()]
            if not self.plan_compatible(side, plan):
                self.message.setText('好友仅支持参战阵位，不能引用自己的背包或修改阵脚等级')
                return
            side.load(side.data,plan)
        except (KeyError,ValueError,IndexError):
            side.load(side.data,{})
            self.message.setText('方案与当前快照不兼容，已恢复原配置')

    def remove_plan(self):
        name=self.saved.currentText()
        if name and QMessageBox.question(self,'删除方案',f'删除「{name}」？')==QMessageBox.Yes:
            self.write_plans({k:v for k,v in self.plans.items() if k!=name})

    def cancel(self):
        self.stop_requested=True
        self.stop.setEnabled(False)

    def bind(self, transport, state, snapshots):
        self.transport, self.state = transport, state
        self.snapshots = snapshots
        self.snapshot_dir = None

    def showEvent(self, event):
        super().showEvent(event)
        # Restoring a minimized window is spontaneous; only entering this page opens the list.
        if self.transport and self.state.installed:
            self.sync_friends(open_list=not event.spontaneous())

    def sync_friends(self, open_list=False):
        self.open_pending = self.open_pending or open_list
        if self.task and not self.task.done():
            self.refresh_pending = True
            return
        self.request('friends')

    def update_friend_label(self, target):
        index = self.friends.findData(target)
        label = self.friends.itemText(index) if index >= 0 else ''
        if label and not label.endswith(' · 已读鬼仆') and target in self.profiles:
            self.friends.setItemText(index, label + ' · 已读鬼仆')

    async def poll_status(self, rpc, token, strikes):
        """查询进度可以重复发送。命令文件偶尔被占用，或游戏忙于批量模拟导致回执超时时，
        跳过这一拍再查，连续失败多次才算真的出错，避免一次失败就中断整局模拟或切磋。"""
        try:
            info = await rpc('status', id=token, role=self.role)
        except (PermissionError, CommandPending, asyncio.TimeoutError) as exc:
            strikes[0] += 1
            LOG.warning('斗法进度查询跳过一次（连续第 %s/%s 次）：%s: %s',
                        strikes[0], STATUS_LOCK_RETRIES, type(exc).__name__, exc)
            if strikes[0] >= STATUS_LOCK_RETRIES:
                raise
            return None
        strikes[0] = 0
        return info

    async def ensure_profile(self, rpc, target):
        """切磋前补读好友鬼仆配置，用于「好友 vs 好友」时按阵法和生辰八字重算。

        游戏内打开该好友的详情页，由详情页自己发请求，被动截获回包后关闭详情页。
        """
        profile = self.profiles.get(target)
        if profile and time.time() * 1000 - profile.get('at', 0) < PROFILE_FRESH_MS:
            return ''
        try:
            info = await rpc('preview', role=self.role, target=target)
        except Exception as exc:
            LOG.warning('切磋前读取好友鬼仆配置失败：target=%s %s: %s', target, type(exc).__name__, exc)
            return f'鬼仆配置读取失败：{exc}'
        if not info.get('profile'):
            LOG.info('切磋前未取得好友鬼仆配置：target=%s %s', target, info.get('message'))
        if info.get('profile'):
            self.profiles = sync_pet_profiles(self.snapshot_dir / self.role, {target: info['profile']})
            self.update_friend_label(target)
        return info.get('message') or ''

    def controls(self, busy):
        self.friends.setEnabled(not busy)
        self.capture.setEnabled(not busy and bool(self.friends.currentData()))
        self.capture.setText('重新切磋' if self.record else '发起切磋')
        self.pair_bar.setEnabled(not busy)
        self.opponent.setEnabled(not busy and (bool(self.record) or self.is_pair() or self.pickers['left'].count() >= 1))
        ready=not busy and bool(self.record)
        if self.is_pair():
            ready = not busy and len(self.pair_records)==2 and all(
                self.pair_records[key]['target']==picker.currentData() for key,picker in self.pickers.items())
        for widget in [*self.inputs.values(),*self.bars.values(),self.simulate,self.mode,self.count,self.preset,self.saved,
                       self.streak,self.streak_costs]:
            widget.setEnabled(ready)
        self.replay.setEnabled(ready and not self.is_pair())
        self.compare.setEnabled(ready and bool(self.plans))
        self.remove.setEnabled(ready and bool(self.plans))
        self.stop.setEnabled(False)
        self.show_energy()

    def request(self, op):
        if self.task and not self.task.done():
            return
        if not self.state or not self.state.installed or self.state.closing:
            self.message.setText('请先连接游戏')
            return
        self.controls(True)
        self.task = asyncio.create_task(self.run_command(op))

    def clear_record(self):
        self.record = None
        self.update_opponent_title()
        self.original.clear()
        self.clear_results()
        self.data=None
        self.pair_records.clear()
        self.previous_left = None
        for side in self.inputs.values():
            side.load(None,{})

    def previous_snapshot(self, target):
        # 旧版分别按平台、小游戏包版本或战斗版本归档。只读查找，保留原文件。
        candidates = []
        for root in (self.snapshots / 'wechat', self.snapshots / 'douyin',
                     self.snapshots.parent / 'douyin-bridge' / 'friend-snapshots'):
            candidates.extend(root.glob(f'*/{self.role}/{target}.json'))
        for source in sorted(candidates, key=lambda p: p.stat().st_mtime_ns, reverse=True):
            try:
                record = json.loads(source.read_text(encoding='utf-8'))
                data = json.loads(record['snapshot'])
                if (str(data['leftTeam']['roleId']) == self.role
                        and str(data['rightTeam']['roleId']) == target
                        and (not self.version or str(data.get('capturedBattleVersion', data.get('version'))) == self.version)
                        and isinstance(record.get('win'), bool) and isinstance(record.get('saved'), str)):
                    return record
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return None

    async def select(self, path, target):
        self.clear_record()
        shared = path.exists()
        record = json.loads(path.read_text(encoding='utf-8')) if shared else self.previous_snapshot(target)
        if not record:
            self.original.setText('首次使用请发起一次真实切磋，将使用当前布阵并正常结算。')
            self.message.setText('采集后可选择自己或该好友作为对手')
            return
        self.data=await self.transport.friend_simulation('inspect',role=self.role,target=target,
            mirror=not self.opponent.currentIndex(),snapshot=record['snapshot'])
        if not shared:
            save_snapshot(path,record)
        if not self.friend_names.get(target):
            self.friend_names[target] = snapshot_name(record)
        self.inputs['left'].load(self.data,{})
        self.switch_side()
        self.record=record
        detail='已记录阵法及词条' if self.data['complete'] else '未匹配阵法，鬼仆仅模拟技能，不重算等级属性'
        self.original.setText(f"快照 {record['saved']} · {detail}。换装后请重新切磋。单次观看，多次后台模拟。")
        self.message.setText('方案基于所选切磋快照。对比会测试原配置和所有已保存方案。')

    def report(self,name,rounds,rules,settings=None):
        summary=summarize(rounds,rules)
        def duration(value):
            return '—' if value is None else f'{value:.1f}s'
        if self.is_pair():
            name += f" · {self.pair_name('left')} vs {self.pair_name('right')}"
        elif self.friend_name() and (self.opponent.currentIndex() or name == '好友切磋 · 实战复现'):
            name = f"{name} vs {self.friend_name()}"
        line=(f"{name} · {summary['count']}局  胜率 {summary['rate']:.1f}%  "
              f"优势 {summary['grade']:+.1f}  净胜 {summary['margin']:+.1f}  "
              f"胜 {duration(summary['win'])} / 负 {duration(summary['loss'])}")
        item=QListWidgetItem(line)
        item.setToolTip(line+f"\n理论最快 {summary['fastest']} 秒 · 提前胜 {summary['early']} · 同分 {summary['ties']}")
        energy = '—'
        if settings and not settings.get('replaySeed'):
            sides = [settings['left'], settings['right']]
            if settings['mode'] == 'season':
                energy = ' / '.join(str(s.get('energy', 100)) for s in sides)
            books = self.inputs['left'].catalog['books']
            tips = [item.toolTip()]
            for label, side in zip(('A 方', 'B 方'), sides):
                names = '、'.join(books.get(i, {}).get('name', str(i)) for i in side.get('banned', []))
                tips.append(f"{label}封禁 · {names or '按游戏规则'}")
            item.setToolTip('\n'.join(tips))
        self.results.insertItem(0,item)
        self.results.scrollToTop()
        self.output.setCurrentIndex(0)
        self.summary.insertRow(0)
        values = [name, energy, str(summary['count']), f"{summary['rate']:.1f}%", f"{summary['grade']:+.1f}",
                  f"{summary['margin']:+.1f}", duration(summary['win']), duration(summary['loss'])]
        for column, value in enumerate(values):
            cell = QTableWidgetItem(value)
            if column:
                cell.setTextAlignment(Qt.AlignCenter)
            cell.setToolTip(item.toolTip())
            self.summary.setItem(0, column, cell)
        self.summary.scrollToTop()

    async def simulate_plans(self, rpc, target, session, compare, replay=False):
        seed=secrets.randbelow(2147483646)
        count=self.count.value()
        mirror=not self.opponent.currentIndex()
        right=self.inputs['right'].options()
        plans=([('原配置',{})]+list(self.plans.items()) if compare else [('当前方案',self.inputs['left'].options())])
        if replay:
            count = 1
            plans = [('实战复现', {})]
        self.stop_requested=False
        streak = {'cost': [cost.value() for cost in self.costs]} if self.streak_active() and not replay else None
        # 与游戏内 STREAK_LIMIT 一致：一轮最多 30 场。
        fights = count*30 if streak else count
        self.stop.setEnabled(compare or count>1 or bool(streak))
        if compare:
            self.clear_results()
        skipped = []
        for name,left in plans:
            if compare and not self.plan_compatible(self.inputs['left'], left):
                skipped.append(name)
                continue
            if self.stop_requested:
                return
            token=uuid.uuid4().hex
            record = self.pair_records['right'] if self.is_pair() else self.record
            params=dict(role=self.role,target=target,id=token,snapshot=record['snapshot'],
                        mode=self.mode.currentData(),mirror=mirror,left=left,right=right,
                        seed=seed,fast=compare,count=count)
            if self.is_pair():
                first = self.pair_records['left']
                params.update(leftSnapshot=first['snapshot'], leftTarget=first['target'], target=record['target'],
                              leftProfile=first['profile'],rightProfile=record['profile'])
            if replay:
                params.update(mode='goodFriend', mirror=False, right={}, fast=True, replaySeed=True,
                              frameLag=replay_frame_lag(self.record.get('rows') or []))
                params.pop('seed')
            if streak:
                params['streak'] = streak
            self.open_damage.hide()
            async def play():
                await rpc('simulate',**params)
                limit=time.monotonic()+360+10*fights
                strikes=[0]
                while True:
                    await asyncio.sleep(0.5)
                    if self.state.closing or session!=self.state.installed:
                        raise ValueError('连接已变化')
                    if self.stop_requested or time.monotonic()>limit:
                        await rpc('cancel',role=self.role,id=token)
                        self.message.setText('模拟已停止或超时，未完成的方案不参与比较')
                        return
                    info=await self.poll_status(rpc,token,strikes)
                    if info is None:
                        continue
                    self.message.setText(name+' · '+info['message'])
                    if info['done']:
                        return info

            notice = ''
            if count==1 and not compare and not replay and not streak and self.damage:
                info, path, notice = await self.damage.trace_simulation(token, play)
                if path:
                    self.damage_path = params['damageReport'] = path.name
                    self.open_damage.show()
                    notice = '已生成本局 PVP 伤害分析'
            else:
                info = await play()
            if not info:
                return
            if notice:
                self.message.setText(self.message.text()+' · '+notice)
            rounds=info.get('rounds',[info] if 'scores' in info else [])
            if (len({r['set'] for r in rounds}) if streak else len(rounds))!=count:
                raise ValueError(info['message'])
            if not compare:
                for i,r in enumerate(rounds,1):
                    a,b=r['scores']
                    self.results.insertItem(0,f"第{i}局  {'胜' if r['win'] else '负'}  {a:.1f} 比 {b:.1f}  {r['seconds']:.2f}s"
                                            + (self.streak_round(r) if streak else ''))
            if replay:
                self.message.setText(replay_check(self.record, rounds[0]))
                self.report('好友切磋 · 实战复现', rounds, info['rules'])
            else:
                self.report(self.mode.currentText()+(' 连战' if streak else '')+' · '+name,rounds,info['rules'],params)
            if streak:
                stats = summarize_streak(rounds)
                self.report_streak(self.summary.item(0,0).text(), stats)
                self.message.setText(name+' · '+streak_text(stats))
            timing = timing_text(info.get('timing'))
            if timing:
                LOG.info('斗法批量模拟耗时：%s · %s 局 · %s · 原始=%s', name, count, timing,
                         json.dumps(info['timing'], ensure_ascii=False))
                self.message.setText(self.message.text() + ' · ' + timing)
            try:
                self.save_history('实战复现' if replay else self.mode.currentText()+(' 连战' if streak else '')+' · '+name,rounds,info['rules'],params)
            except (OSError,sqlite3.Error,ValueError,TypeError) as exc:
                self.message.setText(f'模拟完成，历史保存失败：{exc}')

        if skipped:
            self.message.setText('已跳过与好友阵位或背包不兼容的方案「' + '、'.join(skipped) + '」')

    async def run_command(self, op):
        try:
            session = self.state.installed
            rpc = self.transport.friend_simulation
            if op == 'friends':
                previous = self.friends.currentData()
                open_list, self.open_pending = self.open_pending, False
                data = await rpc('friends',known={uid:p['at'] for uid,p in self.profiles.items()},open=open_list)
                if self.state.closing or session != self.state.installed:
                    return
                same = self.role == data['role'] and self.version == (data.get('version') or '')
                self.friends.clear()
                self.friend_names.clear()
                self.role = data['role']
                self.version = data.get('version') or ''
                key = hashlib.sha256((self.version or 'unknown').encode()).hexdigest()[:20]
                self.snapshot_dir = self.snapshots / key
                if not self.role.isdecimal():
                    raise ValueError('角色编号无效')
                if not same:
                    self.clear_record()
                    self.plan_path=self.snapshots/'plans'/(self.role+'.json')
                    self.plans=json.loads(self.plan_path.read_text(encoding='utf-8')) if self.plan_path.exists() else {}
                    self.saved.clear()
                    self.saved.addItems(list(self.plans))
                if not same or data.get('profiles'):
                    self.profiles = sync_pet_profiles(self.snapshot_dir / self.role, data.get('profiles',{}))
                for row in sorted(data['rows'], key=lambda item: item.get('power') or 0, reverse=True):
                    power = (row.get('power') or 0) / 10000
                    label = f"{row.get('name') or '未知'}  {row.get('server') or ''}  {power:.1f}万"
                    self.friend_names[row['id']] = (row.get('name') or '').strip()
                    if row['id'] in self.profiles:
                        label += ' · 已读鬼仆'
                    self.friends.addItem(label, row['id'])
                folder=self.snapshot_dir/self.role
                files=sorted(folder.glob('*.json'),key=lambda f:f.stat().st_mtime,reverse=True)
                for file in files:
                    if file.stem.isdecimal() and self.friends.findData(file.stem)<0:
                        try:
                            name = snapshot_name(json.loads(file.read_text(encoding='utf-8')))
                        except (OSError, ValueError, KeyError, TypeError, AttributeError):
                            name = ''
                        self.friend_names[file.stem] = name
                        label = f'{name} · 本地快照 {file.stem}' if name else '本地快照 '+file.stem
                        self.friends.addItem(label, file.stem)
                self.refresh_pair_choices(files)
                selected = self.friends.findData(previous) if same else -1
                latest=files[0].stem if files else ''
                self.friends.setCurrentIndex(selected if selected>=0 else max(0,self.friends.findData(latest)))
                if self.is_pair():
                    if same:
                        await self.select_pair(rpc)
                        return
                    self.opponent.setCurrentIndex(0)
                if selected >= 0 and self.record:
                    self.update_opponent_title()
                    return
                op = 'select'
            if op == 'pair':
                await self.select_pair(rpc)
                return
            target = self.pickers['right'].currentData() if self.is_pair() else self.friends.currentData()
            if not target:
                self.clear_record()
                self.message.setText('请在游戏中打开好友列表，等待自动同步')
                return
            if not self.role.isdecimal() or not target.isdecimal() or not self.snapshot_dir:
                raise ValueError('好友或角色编号无效')
            path = self.snapshot_dir / self.role / (target + '.json')
            if op == 'select':
                await self.select(path, target)
                return
            if op in ('simulate','compare','replay'):
                await self.simulate_plans(rpc,target,session,op=='compare',op=='replay')
                return
            profile_note = ''
            if op == 'capture':
                self.message.setText('正在检查好友鬼仆配置')
                profile_note = await self.ensure_profile(rpc, target)
            token = uuid.uuid4().hex
            params = dict(role=self.role, target=target, id=token)
            started = await rpc(op, **params)
            self.message.setText(started['message'])
            deadline = time.monotonic() + 360
            strikes = [0]
            while time.monotonic() < deadline:
                await asyncio.sleep(1)
                if self.state.closing or session != self.state.installed:
                    self.message.setText('游戏连接已变化，请重新打开好友列表')
                    return
                info = await self.poll_status(rpc, token, strikes)
                if info is None:
                    continue
                self.message.setText(info['message'])
                if not info['done']:
                    continue
                if op == 'capture' and info.get('snapshot'):
                    save_snapshot(path, dict(snapshot=info['snapshot'], win=info['win'], books=info.get('books'),
                                             name=self.friend_names.get(target), rows=info.get('rows', []),
                                             saved=datetime.now().strftime('%Y-%m-%d %H:%M')))
                    self.refresh_pair_choices(sorted(path.parent.glob('*.json'), key=lambda p:p.stat().st_mtime, reverse=True))
                    await self.select(path, target)
                    self.message.setText(info['message'] + (' · ' + profile_note if profile_note else ''))
                return
            self.message.setText('等待对局超时，请确认游戏状态')
        except Exception as exc:
            # 界面上只显示一行，完整堆栈和当时的设置写进日志，方便玩家发日志定位。
            LOG.exception('斗法模拟器操作失败：op=%s 对手=%s 规则=%s 次数=%s 角色=%s 好友=%s',
                          op, self.opponent.currentText(), self.mode.currentData(), self.count.value(),
                          self.role, self.friends.currentData())
            self.message.setText(f'操作失败：{exc}')
        finally:
            self.controls(False)
            if self.refresh_pending:
                self.refresh_pending = False
                asyncio.get_running_loop().call_soon(self.sync_friends)
