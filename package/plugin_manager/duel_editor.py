"""Local duel configuration. Plans contain only overrides to the captured lineup."""
from copy import deepcopy
from statistics import fmean

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget)


def summarize(rounds, rules):
    initial, growth, bonus, limit = rules
    if min(rules) <= 0 or not rounds:
        raise ValueError('无有效计分参数或战斗记录')
    gain = 0
    fastest = limit
    for t in range(1, int(limit)+1):
        gain += bonus * growth**t / 2
        if gain > initial:
            fastest = t
            break
    margins, grades, wins, losses = [], [], [], []
    ties = early = 0
    for row in rounds:
        left, right = row['scores']
        seconds = row['seconds']
        (wins if row['win'] else losses).append(seconds)
        ties += left == right
        margins.append(left-right)
        grade = max(-100, min(100, 100*(left-right)/(2*initial)))
        if seconds < limit and max(left,right) > 2*initial and fastest < limit:
            early += row['win']
            grade = (1 if row['win'] else -1) * min(200, 100+100*(limit-seconds)/(limit-fastest))
        grades.append(grade)
    return dict(rate=100*len(wins)/len(rounds), grade=fmean(grades), margin=fmean(margins),
                win=fmean(wins) if wins else None, loss=fmean(losses) if losses else None,
                fastest=fastest, ties=ties, early=early, count=len(rounds))


def summarize_streak(rounds):
    """血月连战按轮汇总。每轮打到双方都输过为止，首局胜者就是这一轮的连战方。"""
    sets = {}
    for row in rounds:
        sets.setdefault(row['set'], []).append(row)
    sides = []
    for index in (0, 1):
        streaks, bouts = [], {}
        for fights in sets.values():
            wins = [row['win'] == (index == 0) for row in fights]
            if wins[0]:
                streaks.append(sum(wins))
            # 首局双方都是新上场；之后只有首局胜者在连战。
            for number, (row, won) in enumerate(zip(fights, wins), 1):
                if number == 1 or wins[0]:
                    bouts.setdefault(number, []).append(
                        (won, row['energy'][index], 100*row['start'][index]/row['max'][index]))
        sides.append(dict(
            first=len(streaks), average=fmean(streaks) if streaks else 0, best=max(streaks, default=0),
            bouts=[dict(number=number, count=len(rows), rate=100*fmean(r[0] for r in rows),
                        energy=fmean(r[1] for r in rows), hp=fmean(r[2] for r in rows))
                   for number, rows in sorted(bouts.items())]))
    return dict(sets=len(sets), fights=len(rounds), sides=sides,
                unfinished=sum(fights[0]['win'] == fights[-1]['win'] for fights in sets.values()))


def streak_text(stats):
    parts = [f"{label} 先胜 {side['first']} 轮，平均连胜 {side['average']:.1f} 场，最高 {side['best']} 场"
             for label, side in zip('AB', stats['sides'])]
    text = f"{stats['sets']} 轮共 {stats['fights']} 场 · " + ' · '.join(parts)
    if stats['unfinished']:
        text += f" · {stats['unfinished']} 轮打满上限未分出结果"
    return text


def button(layout, text, slot):
    widget = QPushButton(text)
    widget.clicked.connect(slot)
    layout.addWidget(widget)
    return widget


def spin(value, maximum, minimum=0):
    widget = QSpinBox()
    widget.setRange(minimum, maximum)
    widget.setValue(value)
    return widget


def tier(book, stage):
    # Complete all branches up to the next named main node.
    nodes = book['nodes']
    cutoff = next((x['level'] for x in nodes if x['name'].startswith(stage)), None)
    if cutoff is None:
        return {}
    end = min((x['level'] for x in nodes if x['level'] > cutoff and
               x['name'].startswith(('三合', '觉醒', '四相'))), default=cutoff+2)
    return {str(x['id']):x['max'] for x in nodes if x['level'] < end}


class SlotEditor(QDialog):
    def __init__(self, parent, kind, index):
        super().__init__(parent)
        self.kind, self.index = kind, str(index)
        self.side = parent
        self.base = parent.data['left' if kind=='books' else 'slots'][index]
        self.catalog = parent.catalog[kind]
        self.old = parent.plan.get(kind, {}).get(self.index, {})
        self.setWindowTitle('编辑天书' if kind=='books' else '编辑鬼仆')
        if kind == 'pets' and index == 0:
            self.resize(480, 680)
        else:
            self.resize(410, 530)
        layout = QVBoxLayout(self)
        self.choice = QComboBox()
        for item in self.catalog.values():
            self.choice.addItem(item['name'], item['id'])
        self.choice.setCurrentIndex(self.choice.findData(self.old.get('id',self.base['id'])))
        layout.addWidget(self.choice)
        self.own = QComboBox()
        self.own.addItems(['继承上次设置 · 新皮肤默认满级', '使用自身数据 · 背包最高等级同名鬼仆'])
        self.own.setCurrentIndex(int(bool(self.old.get('uid'))))
        if kind=='pets':
            if self.side.data.get('guest'):
                layout.addWidget(QLabel('继承当前阵位设置，替换后的新皮肤默认满级。'))
            else:
                layout.addWidget(self.own)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        layout.addWidget(self.area)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        self.ok = box.button(QDialogButtonBox.Ok)
        box.accepted.connect(self.save)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.Reset).clicked.connect(lambda: self.finish({}))
        layout.addWidget(box)
        self.choice.currentIndexChanged.connect(self.switch_pet if kind == 'pets' else self.reload)
        self.own.currentIndexChanged.connect(self.reload)
        self.reload()

    @staticmethod
    def skill_positions(item):
        # A pet can have one or two basic skills. Match reincarnation skills
        # by unlock stage, so they never become a second basic skill.
        counts = {}
        for skill in item['skills']:
            stage = skill['stage']
            position = counts.get(stage, 0)
            counts[stage] = position + 1
            yield (stage, position), str(skill['id'])

    def switch_pet(self):
        previous = self.catalog[self.rendered_id]
        target = self.catalog[self.choice.currentData()]
        values = {'level': self.fields['level'][0].value()}
        rank = self.fields['rank'][0]
        if target['ranked'] and rank.isEnabled():
            values['rank'] = rank.value()
        old_skills = dict(self.skill_positions(previous))
        for position, key in self.skill_positions(target):
            field = self.fields.get('skills.' + old_skills.get(position, ''))
            if field and field[0].isEnabled():
                values.setdefault('skills', {})[key] = field[0].value()
        for old, new in zip(previous['skins'], target['skins']):
            field = self.fields.get('skins.' + str(old['id']))
            if field and (field[0].value() != field[1] or self.own.currentIndex()
                          or self.rendered_id != self.base['id']):
                values.setdefault('skins', {})[str(new['id'])] = field[0].value()
        values['passives'] = {str(i): [select.currentData(), level.value()]
                              for i, (select, level, _, _) in enumerate(self.passives)}
        # A bag uid belongs to one pet only. Carry the displayed values,
        # never the previous pet's identity or a different bag entry.
        self.own.blockSignals(True)
        self.own.setCurrentIndex(0)
        self.own.blockSignals(False)
        self.reload(inherited=values)

    def field(self, name, key, value, maximum, minimum=0):
        group, _, sub = key.partition('.')
        default = self.patch.get(group,{}).get(sub,value) if sub else self.patch.get(group,value)
        widget = spin(default, maximum, minimum)
        self.form.addRow(name,widget)
        self.fields[key] = (widget,value)
        widget.setSuffix(f' / {maximum}')
        return widget

    def passive_rows(self, source):
        catalog = {x['id']: x for x in self.side.data.get('passives', [])}
        original = source.get('passives', [])
        if not catalog or not original:
            return
        header = QHBoxLayout()
        header.addWidget(QLabel('阵眼被动'))
        header.addStretch()
        button(header, '被动满级', self.max_passives)
        button(header, '恢复被动', self.reset_passives)
        self.form.addRow(header)
        colors = {2:'绿', 3:'蓝', 4:'紫', 5:'橙', 6:'红'}
        for i, pair in enumerate(original):
            ident, level = self.patch.get('passives', {}).get(str(i), pair)
            row = QHBoxLayout()
            select = QComboBox()
            for skill in sorted(catalog.values(), key=lambda x: (-x['quality'], x['id'])):
                quality = colors.get(skill['quality'], str(skill['quality']))
                select.addItem(f"【{quality}】{skill['name']}", skill['id'])
            select.setCurrentIndex(select.findData(ident))
            value = spin(level, catalog.get(ident, {}).get('max', 1), 1)
            row.addWidget(select, 1)
            row.addWidget(value)
            self.form.addRow(f'被动 {i+1}', row)
            effect = QLabel()
            effect.setWordWrap(True)
            self.form.addRow('', effect)
            self.passives.append((select, value, effect, pair))
            select.currentIndexChanged.connect(self.refresh_passives)
            value.valueChanged.connect(self.refresh_passives)
        self.passive_catalog = catalog
        self.refresh_passives()

    def refresh_passives(self):
        ids = [select.currentData() for select, *_ in self.passives]
        valid = True
        for select, value, effect, _ in self.passives:
            ident = select.currentData()
            skill = self.passive_catalog.get(ident)
            if not skill:
                effect.setText('当前版本缺少这个被动，请重新选择')
                valid = False
                continue
            value.setMaximum(skill['max'])
            value.setSuffix(f" / {skill['max']}")
            if ids.count(ident) > 1:
                effect.setText('同一被动不能重复装备')
                valid = False
            else:
                effect.setText(skill['effects'][value.value()-1])
        self.ok.setEnabled(valid)

    def max_passives(self):
        for _, level, _, _ in self.passives:
            level.setValue(level.maximum())

    def reset_passives(self):
        for select, level, _, pair in self.passives:
            select.setCurrentIndex(select.findData(pair[0]))
            level.setValue(pair[1])

    def reload(self, *, inherited=None):
        self.passives = []
        self.ok.setEnabled(True)
        page = QWidget()
        self.area.setWidget(page)
        self.form = QFormLayout(page)
        self.fields = {}
        ident = self.choice.currentData()
        item = self.catalog[ident]
        same = ident == self.base['id']
        self.rendered_id = ident
        self.patch = self.old if ident == self.old.get('id',self.base['id']) else {}
        if inherited is not None:
            self.patch = inherited
        if self.kind=='books':
            level=self.field('天书等级','level',self.base['level'] if same else item['level'],item['max'],1)
            bar=QHBoxLayout()
            self.form.addRow(bar)
            def fill(stage):
                level.setValue(item['max'])
                for key,value in tier(item,stage).items():
                    self.fields['nodes.'+key][0].setValue(value)
            if item['nodes']:
                button(bar,'满两仪',lambda: fill('两仪'))
                button(bar,'满三合',lambda: fill('三合'))
                button(bar,'清空觉醒',lambda: [w.setValue(0) for k,(w,_) in self.fields.items() if k.startswith('nodes.')])
            for node in sorted(item['nodes'],key=lambda x:x['level']):
                self.field(node['name'],'nodes.'+str(node['id']),node['value'],node['max'])
            return
        self.own.model().item(1).setEnabled(bool(item['own']))
        if not item['own'] and self.own.currentIndex():
            self.own.setCurrentIndex(0)
            return
        own = item['own'] if self.own.currentIndex() else None
        if bool(own)!=bool(self.patch.get('uid')):
            self.patch={}
        source = own or self.base
        limits = self.side.data['limits']
        rank=self.field('轮回阶数', 'rank',source['rank'] if item['ranked'] else 0,len(limits)-1 if item['ranked'] else 0)
        rank.setEnabled(item['ranked'])
        level=self.field('鬼仆等级','level',source['level'],max(limits),1)
        level.setToolTip('按快照词条重算属性' if self.side.data['complete'] else '旧快照缺少词条，等级不重算属性')
        if self.side.data.get('guest') and self.side.data['complete']:
            weight = self.side.data['weights'][int(self.index)] / 100
            self.form.addRow(QLabel(f'使用好友生辰八字 · 阵位属性比例 {weight:g}%'))
        elif self.side.data.get('guest'):
            level.setEnabled(self.index=='0')
            hint = ('阵眼仅计算固定成长，洗练加成保持快照值。' if self.index=='0'
                    else '缺少好友阵法比例，阵脚等级固定为快照值。')
            level.setToolTip(hint)
            self.form.addRow(QLabel(hint))
            if self.index=='0' and self.side.data.get('eyeGrowth'):
                self.growth_preview = QLabel()
                self.form.addRow('较快照', self.growth_preview)
                def show_growth(value):
                    delta = value - self.base['level']
                    names = {2:'基础攻击', 5:'基础生命'}
                    self.growth_preview.setText('  '.join(
                        f'{names[k]} {stat*delta:+g}' for k,stat in self.side.data['eyeGrowth'] if k in names))
                level.valueChanged.connect(show_growth)
                show_growth(level.value())
        support=self.index!='0' and self.side.data['complete'] and not self.base['link']
        if support and not item.get('embattle'):
            self.form.addRow(QLabel('未连携的普通阵脚只提供布阵属性。'))
            return
        prior = dict(self.skill_positions(self.catalog[self.base['id']]))
        entries=[]
        for (position, key), x in zip(self.skill_positions(item), item['skills']):
            if support and x['stage']:
                continue
            prev = key if own else prior.get(position, key)
            value=min(x['max'],source['skills'].get(prev) or 1)
            w=self.field(x['name']+(' · '+str(x['stage'])+'阶' if x['stage'] else ''),'skills.'+key,value,x['max'],1)
            entries.append((w,x['stage']))
        def unlock():
            for widget,stage in entries:
                widget.setEnabled(rank.value()>=stage)
        rank.valueChanged.connect(unlock)
        unlock()
        for skin in item['skins']:
            key=str(skin['id'])
            value=source['skins'].get(key,0) if same or own else skin['max']
            self.field('皮肤 · '+skin['name'],'skins.'+key,value,skin['max'])
        if self.index == '0':
            self.passive_rows(source)
        else:
            self.form.addRow(QLabel('只有阵眼鬼仆的被动参与战斗。'))
        if not self.side.data['complete']:
            self.form.addRow(QLabel('按已解锁技能推断最低轮回阶数，调整轮回仅模拟技能。'))
        elif self.index!='0' and not self.base['link']:
            self.form.addRow(QLabel('非连携阵脚只计算阵法属性与特殊布阵技能。'))
        self.form.addRow(QLabel('皮肤 0 级表示未拥有。'))

    def save(self):
        if not self.ok.isEnabled():
            return
        patch={}
        for i, (select, level, _, original) in enumerate(self.passives):
            pair = [select.currentData(), level.value()]
            if pair != original:
                patch.setdefault('passives', {})[str(i)] = pair
        ident=self.choice.currentData()
        if ident!=self.base['id']:
            patch['id']=ident
        if self.kind=='pets' and self.own.currentIndex():
            patch['uid']=self.catalog[ident]['own']['uid']
        for key,(widget,initial) in self.fields.items():
            if widget.isEnabled() and widget.value()!=initial:
                group,_,sub=key.partition('.')
                if sub:
                    patch.setdefault(group,{})[sub]=widget.value()
                else:
                    patch[group]=widget.value()
        if patch:
            patch['id']=ident
        self.finish(patch)

    def finish(self, patch):
        values=self.side.plan.setdefault(self.kind,{})
        if patch:
            values[self.index]=patch
        else:
            values.pop(self.index,None)
        self.side.render()
        self.accept()


class Side(QWidget):
    def __init__(self):
        super().__init__()
        self.data=None
        self.plan={}
        self.readonly=False
        col=QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        self.tabs=QTabWidget()
        self.lists={}
        for key,label in [('books','天书'),('pets','鬼仆')]:
            view=QListWidget()
            view.itemDoubleClicked.connect(self.edit)
            self.lists[key]=view
            self.tabs.addTab(view,label)
        self.tabs.setMinimumHeight(118)
        col.addWidget(self.tabs, 1)
        self.ban_bar = QWidget()
        bans = QHBoxLayout(self.ban_bar)
        bans.setContentsMargins(0, 0, 0, 0)
        self.ban_status = QLabel('按游戏规则封禁')
        bans.addWidget(self.ban_status, 1)
        self.clear_bans = button(bans, '清空封禁', self.uncheck_books)
        self.clear_bans.setProperty('size', 'sm')
        self.clear_bans.setProperty('variant', 'ghost')
        self.clear_bans.setEnabled(False)
        self.lists['books'].itemChanged.connect(self.update_bans)
        col.addWidget(self.ban_bar)
        self.tools=QWidget()
        bar=QHBoxLayout(self.tools)
        bar.setContentsMargins(0,0,0,0)
        button(bar,'编辑',self.edit)
        button(bar,'全满级',lambda:self.fill(None))
        button(bar,'满两仪',lambda:self.fill('两仪'))
        button(bar,'满三合',lambda:self.fill('三合'))
        col.addWidget(self.tools)
        self.tabs.currentChanged.connect(self.show_book_actions)
        self.energy=spin(100,100,1)
        self.energy.setPrefix('耐力 ')
        self.energy.setToolTip('血月耐力 1～100，仅用于本地模拟')
        self.energy.setStyleSheet('QSpinBox { padding: 2px 22px 2px 8px; }')
        self.energy.setMinimumWidth(108)
        self.tabs.setCornerWidget(self.energy, Qt.TopRightCorner)

    def update_bans(self):
        view = self.lists['books']
        count = sum(view.item(i).checkState() == Qt.Checked for i in range(view.count()))
        self.clear_bans.setEnabled(count > 0)
        self.ban_status.setText(f'已指定封禁 {count} 本' if count else '按游戏规则封禁')
        self.ban_status.setToolTip(self.ban_names())

    def ban_names(self):
        view = self.lists['books']
        return '、'.join(self.catalog['books'][view.item(i).data(Qt.UserRole)]['name']
                        for i in range(view.count()) if view.item(i).checkState() == Qt.Checked)

    def uncheck_books(self):
        view = self.lists['books']
        for i in range(view.count()):
            view.item(i).setCheckState(Qt.Unchecked)
        self.plan.pop('banned', None)

    def show_book_actions(self,index):
        self.ban_bar.setVisible(index == 0)
        for action in self.tools.findChildren(QPushButton)[1:]:
            action.setVisible(index==0)

    def load(self, data, plan, readonly=False):
        self.data,self.plan,self.readonly=data,deepcopy(plan),readonly
        self.catalog={k:{x['id']:x for x in data[src]} for k,src in [('pets','pets'),('books','catalog')]} if data else {}
        self.energy.setValue(plan.get('energy',100))
        self.tools.setVisible(not readonly)
        if readonly:
            self.tabs.setCurrentIndex(0)
        self.tabs.setTabVisible(1,not readonly)
        self.render()

    def edit(self):
        if not self.data or self.readonly:
            return
        kind='books' if self.tabs.currentIndex()==0 else 'pets'
        self.options()
        index=self.lists[kind].currentRow()
        if kind=='pets' and index>=0:
            index=self.lists[kind].currentItem().data(Qt.UserRole)
        if index>=0 and (kind=='books' or self.data['slots'][index]):
            SlotEditor(self,kind,index).exec()

    def fill(self,stage):
        self.options()
        for i,book in enumerate(self.data['left']):
            edit=self.plan.setdefault('books',{}).setdefault(str(i),{})
            item=self.catalog['books'][edit.get('id',book['id'])]
            nodes=tier(item,stage) if stage else {}
            if not stage or nodes:
                edit['id']=item['id']
                edit['level']=item['max']
            if nodes:
                edit.setdefault('nodes',{}).update(nodes)
        self.render()

    def render(self):
        for view in self.lists.values():
            view.clear()
        self.update_bans()
        if not self.data:
            return
        for i,b in enumerate(self.data['right' if self.readonly else 'left']):
            edit=self.plan.get('books',{}).get(str(i),{})
            item=self.catalog['books'][edit.get('id',b['id'])]
            lv=edit.get('level',b['level'] if item['id']==b['id'] else item['level'])
            nodes=edit.get('nodes',{})
            active=[n['name'].split('·')[0]+str(nodes.get(str(n['id']),n['value'])) for n in item['nodes']
                    if n['name'].startswith(('两仪','三合')) and nodes.get(str(n['id']),n['value'])]
            label=('● ' if edit else '')+item['name']+'  Lv.'+str(lv)
            if not self.readonly:
                label+='  '+' '.join(active)
            row=QListWidgetItem(label,self.lists['books'])
            row.setData(Qt.UserRole,item['id'])
            row.setCheckState(Qt.Checked if item['id'] in self.plan.get('banned',[]) else Qt.Unchecked)
            row.setToolTip('勾选后，本次模拟将封禁这一方的这本天书')
        self.update_bans()
        if self.readonly:
            return
        for i,p in enumerate(self.data['slots']):
            if not p:
                continue
            edit=self.plan.get('pets',{}).get(str(i),{})
            pet=self.catalog['pets'][edit.get('id',p['id'])]
            source=pet['own'] if edit.get('uid') else p
            if not source:
                raise ValueError('方案中的鬼仆已不在背包')
            label=('● ' if edit else '')+('阵眼' if not i else f'阵脚 {i}')+'   '+pet['name']
            if edit.get('passives'):
                label+=f" · 改动被动 {len(edit['passives'])} 项"
            if self.data.get('guest') and not self.data['complete'] and i:
                label=label.replace(f'阵脚 {i}', f'连携位 {i}', 1)
            elif p.get('link'):
                label+=' · 连携'
            rank=edit.get('rank',source['rank'] if pet['ranked'] else 0)
            row=QListWidgetItem(label+f"   Lv.{edit.get('level',source['level'])} · {rank}阶",self.lists['pets'])
            row.setData(Qt.UserRole,i)
        for view in self.lists.values():
            view.setCurrentRow(0)

    def options(self):
        view=self.lists['books']
        self.plan['banned']=[view.item(i).data(Qt.UserRole) for i in range(view.count())
                             if view.item(i).checkState()==Qt.Checked]
        if not self.plan['banned']:
            self.plan.pop('banned')
        for kind in ('books','pets'):
            if kind in self.plan:
                self.plan[kind]={k:v for k,v in self.plan[kind].items() if v}
        if self.energy.value()!=100:
            self.plan['energy']=self.energy.value()
        else:
            self.plan.pop('energy',None)
        if self.readonly:
            return {k: deepcopy(self.plan[k]) for k in ('energy', 'banned') if k in self.plan}
        return deepcopy(self.plan)
