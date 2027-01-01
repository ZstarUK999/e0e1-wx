"""血月战场。面板与悬浮球同步配置，游戏侧按事件或提前量执行半自动与刨地策略。"""

from __future__ import annotations

import asyncio
import copy
import logging
import json
import time
import uuid
from datetime import datetime

from ..store import BLOODMOON_POWER_MAX, active_relations, beijing_today

LOG = logging.getLogger('plugin_manager')


def _timing_text(timing: dict) -> str:
    """落地延迟校准的面板摘要：挑战延迟区间、样本来源、两发命中与落地偏移。"""
    source = {'challenge': '挑战', 'pooled': '借用加速/行军', 'fallback': '无样本，用配置值'}
    c = timing.get('challenge') or {}
    shots = timing.get('shots') or {}

    def rate(key: str) -> str:
        row = shots.get(key) or shots.get(int(key)) or {}
        return f"{row.get('accepted', 0)}/{row.get('sent', 0)}"
    offset = timing.get('landing_offset_median')
    tail = f"；落地偏移中位 {offset}ms" if offset is not None else ''
    names = {'arrival': '到达', 'battle': '对战结束', 'guard': '守卫结束'}
    modes = {'double': '双发', 'early': '早单发', 'late': '晚单发'}
    shot_modes = timing.get('shot_modes') or {}
    if shot_modes:
        tail += '；发射方式 ' + '、'.join(f"{names.get(k, k)}{modes.get(v, v)}" for k, v in sorted(shot_modes.items()))
    return (f"落地延迟 {c.get('low', 0)}～{c.get('high', 0)}ms（{source.get(c.get('source'), c.get('source'))}，"
            f"{c.get('count', 0)} 个挑战样本）；两发间隔 {timing.get('gap_ms', 0)}ms；"
            f"第一发 {rate('1')}，第二发 {rate('2')}{tail}")


def _rank_text(rank) -> str:
    """自动强攻的阴司顺序：用户拖过就按拖的，否则敌对在前、中立在后。"""
    names = {'enemy': '敌对', 'neutral': '中立'}
    rows = [f"{row.get('name')}（{names.get(row.get('relation'), '')}，可杀 {row.get('kills', 0)}）" for row in rank or []]
    return '；强攻顺序 ' + ' > '.join(rows) if rows else ''


_DECISION_LOG = {}


def _decision(name: str, payload: dict) -> None:
    """常规采样仅 DEBUG 且每类最多30秒一条；重要决策只在依据变化时记 INFO。"""
    routine = name in {'poll', 'marks', 'speed', 'attack', 'flags_snapshot',
                       'march_snapshot', 'candidate_snapshot'} or (
        name.startswith('target_') and name not in {'target_selected', 'target_threshold'})
    level = logging.DEBUG if routine else logging.INFO
    if not LOG.isEnabledFor(level):
        return
    now = time.monotonic()
    previous = _DECISION_LOG.get(name)
    if routine and previous is not None and now - previous[1] < 30:
        return
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    if routine or previous is None or previous[0] != encoded:
        LOG.log(level, '血月决策 %s %s', name, encoded)
        _DECISION_LOG[name] = (encoded, now)

SOURCE_TEXT = {
    'season_map': '战场同步数据（含战旗）',
    'preview_signup': '入场前报名名单（战旗未下发）',
    'none': '暂无可用数据源',
}


def _hp_line(kind, detail) -> str:
    """把血量／鬼仆记录事件写成面板上的一行；其它事件返回空串。"""
    if kind not in ('hp_battle', 'hp_replay', 'hp_pet_changed', 'hp_pet_swap') or not isinstance(detail, dict):
        return ''
    stamp = ''
    if detail.get('server_time'):
        stamp = datetime.fromtimestamp(float(detail['server_time']) / 1000).strftime('%H:%M:%S') + ' '
    if kind == 'hp_pet_changed':
        return f"{stamp}换阵眼：{detail.get('from')} → {detail.get('to')}"
    if kind == 'hp_pet_swap':
        return f"{stamp}换鬼仆按钮：{detail.get('message')}"
    if kind == 'hp_battle':
        target = '守卫' if detail.get('robot') else f"玩家 {detail.get('other') or '未知'}"
        return (f"{stamp}第 {detail.get('n')} 局 对{target} {detail.get('result')}：阵眼 {detail.get('pet_name')}，"
                f"开局预估 {detail.get('start_text')}，下场 {detail.get('next_text')}（耐力 {detail.get('energy_after')}）")
    matched = f"第 {detail['matched']} 局" if detail.get('matched') else '未对上记录的对局'
    percent = detail.get('start_percent')
    text = (f"{stamp}回放（{matched}）：实际鬼仆 {detail.get('pet_name')}，"
            f"实际开局 {'未知' if percent is None else str(percent) + '%'}（耐力 {detail.get('energy')}）")
    if detail.get('predicted_text'):
        text += f"，当时预估 {detail['predicted_text']}"
    return text + (f"。结论：{detail['verdict']}" if detail.get('verdict') else '')


class SeasonFeature:
    def __init__(self, transport, state, panel, store):
        self.transport = transport
        self.state = state
        self.panel = panel
        self.store = store
        self._injected = False
        self._probing = False
        self._scan_ready = False
        self._battle_live = False
        self.player_db = None
        self._next_probe = 0.0
        self.scan_interval_ms = 1000
        self._marks = None
        self._hp_forecast = None
        self._next_mark_check = 0.0
        self._lock = asyncio.Lock()
        self._automation_lock = asyncio.Lock()
        self._automation_config = None
        self._controller_id = uuid.uuid4().hex
        self._event_stream = None
        self._event_cursor = 0
        self._overlay_control_seq = 0
        self._next_events = 0.0
        self._config_task = None
        self._battles = 0
        self._snapshot = None
        self._power_cache = {}
        self._power_epoch = 0
        self._config_epoch = 0
        self._match_missing = None
        self._logged_config = None
        self._log_configuration()
        self.store.changed.connect(self._configuration_changed)

    def _configuration_changed(self, _state) -> None:
        self._config_epoch += 1
        self._log_configuration()
        if self._injected and self.state.installed and not self.state.closing:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            if self._config_task is None or self._config_task.done():
                self._config_task = loop.create_task(self._push_configuration())

    def _log_configuration(self) -> None:
        """血月设置改了什么：逐项记旧值和新值，不论此时有没有连上游戏。"""
        current = self.store.snapshot().get('bloodmoon') or {}
        previous, self._logged_config = self._logged_config, current
        if previous is None:
            LOG.info('血月当前设置：%s', json.dumps(current, ensure_ascii=False, sort_keys=True, default=str))
            return
        changes = {}

        def compare(old, new, path):
            if isinstance(old, dict) and isinstance(new, dict):
                for key in sorted(set(old) | set(new)):
                    compare(old.get(key), new.get(key), f'{path}.{key}' if path else key)
            elif old != new:
                changes[path] = [old, new]
        compare(previous, current, '')
        if changes:
            LOG.info('血月设置变更：%s', json.dumps(changes, ensure_ascii=False, default=str))

    async def _push_configuration(self) -> None:
        try:
            while self._injected and self.state.installed and not self.state.closing:
                epoch = self._config_epoch
                await self._sync_automation(self.store.snapshot().get('bloodmoon') or {})
                if epoch == self._config_epoch:
                    return
        except Exception as exc:
            LOG.warning('血月配置下发失败，下次重试：%s', exc)

    # ── 面板入口 ──

    def request(self, op: str, args: dict | None = None) -> None:
        if self.state.closing or not self.state.installed:
            self.panel.set_message('血月功能需要游戏与插件就绪')
            return
        asyncio.create_task(self.handle(op, args or {}))

    async def handle(self, op: str, args: dict) -> None:
        LOG.info('血月面板操作：op=%s args=%r injected=%s battles=%s', op,args,self._injected,self._battles)
        if op == 'probe' and args.get('on') and not (self.store.snapshot().get('bloodmoon') or {}).get('enabled'):
            LOG.info('血月探测未启动：总开关关闭 op=%s args=%r', op, args)
            self.panel.set_message('请先开启血月总开关，再开始战旗探测')
            return
        if op == 'reset':
            # 与动作共用锁；远端没有明确复位成功时保留停止标记。
            async with self._lock:
                try:
                    result = await self.transport.season_call('reset')
                    LOG.info('血月远程复位回执：%r', result)
                    if not isinstance(result, dict) or result.get('ok') is not True:
                        raise RuntimeError('未取得成功复位回执')
                except Exception as exc:
                    LOG.exception('复位血月脚本失败，保留停止状态：%s', exc)
                    self.panel.set_message(f'复位失败，保留停止状态：{exc}')
                    return
                self._reset_local()
                LOG.info('血月远程与本地复位成功')
                self.panel.set_message('已复位：清除结果未知状态与计数')
            return
        try:
            await self._ensure_injected()
            if op == 'probe':
                self.set_probing(bool(args.get('on')))
                if self._probing and self._scan_ready:
                    await self.probe_once()
                elif self._probing:
                    self.panel.set_message('等待进入血月战场，入场后自动读取战旗')
            elif op == 'target':
                result = await self.transport.season_call('target', dict(args)) or {}
                self.panel.set_targets(result.get('target'), result.get('strike'))
            elif op == 'diagnose':
                info = await self.transport.season_call('diagnose')
                LOG.info('血月完整诊断：%r', info)
                self.panel.set_message(self._describe(info))
                LOG.info('血月诊断：%s', self._describe(info))
        except Exception as exc:
            LOG.exception('血月操作失败：op=%s，%s', op, exc)
            self.panel.set_message(f'血月操作失败：{exc}')

    def _reset_local(self) -> None:
        self._battles = 0
        self._automation_config = None
        self._next_events = 0.0
        self._overlay_control_seq = 0

    def set_probing(self, on: bool) -> None:
        if bool(on) != self._probing:
            self._power_epoch += 1
        self._probing = bool(on)
        self.panel.set_probe_running(self._probing)
        if not self._probing:
            self._next_probe = 0.0

    async def _ensure_injected(self) -> None:
        if self._injected:
            return
        LOG.info('开始注入血月脚本')
        await self.transport.season_inject()
        self._injected = True
        LOG.info('血月脚本已注入：战旗探测/加速/挑战/隐匿状态标注可用')

    async def wait_operation(self) -> None:
        """关闭前等当前这一步走完，不打断在途的加速/挑战。"""
        async with self._lock:
            return

    def reset(self) -> None:
        """会话结束后丢弃注入标记与运行态。"""
        self._injected = False
        self._probing = False
        self._scan_ready = False
        self._battle_live = False
        self._marks = None
        self._hp_forecast = None
        self._automation_config = None
        self._event_stream = None
        self._event_cursor = 0
        self._overlay_control_seq = 0
        self._next_events = 0.0
        self._battles = 0
        self._snapshot = None
        self._power_cache.clear()
        self._power_epoch += 1
        self.panel.set_probe_running(False)

    # ── 每秒轮询 ──

    def set_match(self, match) -> None:
        """匹配结果页面里的本场对手阴司，不要求血月总开关已打开。"""
        if not isinstance(match, dict):
            return
        if match.get('why'):
            self.note_match_missing(match)
            return
        self._match_missing = None
        if self.panel.set_match(match):
            relations = active_relations((self.store.snapshot().get('bloodmoon') or {}).get('relations'))
            legions = [{**row, 'relation': relations['legions'].get(str(row.get('id')), relations.get('default', 'enemy'))}
                       for row in match['rows']]
            LOG.info('已读取今日血月匹配结果：day=%s bTimeId=%s warId=%s selfId=%s，对手阴司 %s 个：%s',
                     match.get('day'), match.get('bTimeId'), match.get('warId') or '-', match.get('selfId'),
                     len(legions), json.dumps(legions, ensure_ascii=False))

    def note_match_missing(self, reason: dict, level: int = logging.INFO) -> None:
        """没读到匹配结果的原因，只在变化时记一条。"""
        encoded = json.dumps(reason, ensure_ascii=False, sort_keys=True, default=str)
        if encoded != self._match_missing:
            self._match_missing = encoded
            LOG.log(level, '未读到血月匹配结果：%s', encoded)

    def _expire_relations(self, relations: dict) -> None:
        """阴司关系当天有效：过了当天清掉；旧版本没有日期的设置从今天起算。"""
        today, day = beijing_today(), relations.get('legions_day') or ''
        daily = bool(relations.get('legions') or relations.get('order'))
        expired = daily and bool(day) and day != today
        if daily and day != today:
            if day:
                LOG.info('阴司关系和攻打顺序已过期，清空 %s 的 %s 条关系', day, len(relations.get('legions') or {}))
                self.store.set_bloodmoon({'relations': {'legions': {}, 'order': [], 'legions_day': ''}})
            else:
                self.store.set_bloodmoon({'relations': {'legions_day': today}})
        self.panel.expire_legions(expired)

    async def poll(self, config: dict) -> None:
        config_epoch = self._config_epoch
        bloodmoon = config.get('bloodmoon') or {}
        self._expire_relations(bloodmoon.get('relations') or {})
        ready = self.state.installed and not self.state.closing
        _decision('poll', {'config': bloodmoon, 'installed': bool(self.state.installed), 'closing': self.state.closing, 'injected': self._injected, 'probing': self._probing, 'probe_due': time.monotonic() >= self._next_probe})
        self.panel.set_ready(ready)
        voice = getattr(self, 'voice', None)
        if not ready or not bloodmoon.get('enabled'):
            self._scan_ready = False
            self._battle_live = False
            if voice is not None:
                voice.poll(config)
            if not bloodmoon.get('enabled') and self._probing:
                LOG.info('血月总开关关闭：停止战旗探测，保留子功能设置')
                self.set_probing(False)
            if self._injected and not bloodmoon.get('enabled'):
                # 总开关关掉就顺手停掉标注，不在页面里继续跑
                try:
                    result = await self.transport.season_call('stop')
                    if not isinstance(result,dict) or result.get('ok') is not True:
                        raise RuntimeError('JS停止未确认')
                    LOG.info('血月JS循环及反隐已停止：总开关关闭')
                    await self.drain_events()
                except Exception as exc:
                    LOG.exception('停止血月脚本失败：%s', exc)
                    return  # Retry cleanup while the switch remains off.
                self._injected = False
                self._automation_config = None
                self._marks = None
                self._hp_forecast = None
            return
        try:
            await self._ensure_injected()
            if config_epoch != self._config_epoch or self.state.closing:
                return
            if self._lock.locked():
                return
            async with self._lock:
                if config_epoch != self._config_epoch or self.state.closing:
                    return
                await self._sync_automation(bloodmoon)
            if config_epoch != self._config_epoch or self.state.closing:
                return
            if voice is not None and self._battle_live:
                voice.poll(config)
            await self._sync_marks(bloodmoon)
            await self._sync_hp_forecast(bloodmoon)
            if not self._scan_ready:
                return
            if self._probing and time.monotonic() >= self._next_probe:
                interval = max(1, int((bloodmoon.get('flag_probe') or {}).get('refresh_seconds') or 5))
                self._next_probe = time.monotonic() + interval
                await self.probe_once()
        except Exception as exc:
            if voice is not None:
                voice.reset()
            LOG.exception('血月轮询失败：%s', exc)

    async def _sync_hp_forecast(self, bloodmoon: dict) -> None:
        # 不限于战场内：离场后点开自己的回放，才能读到那一局实际上场的鬼仆。
        on = bool((bloodmoon.get('hp_forecast') or {}).get('enabled'))
        if on == bool(self._hp_forecast):
            return
        result = await self.transport.season_call('hpForecast', {'on': on})
        if not isinstance(result, dict) or result.get('ok') is not True:
            LOG.error('换鬼仆测试设置失败：on=%s receipt=%r', on, result)
            return
        self._hp_forecast = on
        LOG.info('换鬼仆测试：%s', '开启' if on else '关闭')

    async def _sync_marks(self, bloodmoon: dict) -> None:
        if not self._battle_live and self._marks is None:
            return
        on = self._battle_live and bool((bloodmoon.get('stealth_mark') or {}).get('enabled'))
        _decision('marks', {'on': on, 'previous': self._marks})
        if on != self._marks:
            result = await self.transport.season_call('marks', {'on': on})
            if not isinstance(result, dict) or result.get('ok') is not True:
                LOG.error('隐匿状态标注设置失败：on=%s receipt=%r', on, result)
                return
            self._marks = on
            LOG.info('隐匿头像/行军路线显示：%s receipt=%r', '开启' if on else '关闭', result)
        if on and self._scan_ready and time.monotonic() >= self._next_mark_check:
            self._next_mark_check = time.monotonic() + 30
            info = await self.transport.season_call('diagnose')
            LOG.debug('血月标注定时诊断：%r', info)
            if isinstance(info, dict) and info.get('marks_enabled') is False:
                await self.transport.season_call('marks', {'on': True})
                LOG.info('已恢复脚本更新后停止的隐匿标注定时器')
            if isinstance(info, dict) and info.get('mark_error'):
                LOG.error('血月标注定时器异常：%r', info['mark_error'])

    # ── 战旗探测 ──

    async def probe_once(self) -> None:
        epoch=self._power_epoch
        result = await self.transport.season_call('flags')
        if self.state.closing or epoch!=self._power_epoch:
            return
        _decision('flags_snapshot', {'snapshot': result})
        if not isinstance(result, dict):
            LOG.error('战旗读取返回无效类型：%r', result)
            return
        if not result.get('ok'):
            LOG.warning('战旗读取失败：%r', result)
            self.panel.set_flags([], f"读取失败：{result.get('message') or '未知原因'}")
            return
        if self._snapshot and self._snapshot.get('war_id') != result.get('war_id'):
            self._power_epoch += 1
            self._power_cache.clear()
        self._snapshot = copy.deepcopy(result)
        if self.player_db and result.get('war_id') and result.get('source')=='season_map':
            epoch=self._power_epoch
            try:
                saved=await asyncio.to_thread(self.player_db.save_bloodmoon_probe,str(result['war_id']),result.get('groups') or [])
                if epoch!=self._power_epoch or self.state.closing:
                    return
                for role_id,power in saved.items():
                    self._power_cache[role_id]=power
            except Exception:
                LOG.exception('保存血月战旗和战力快照失败')
        self._render_flags()

    def _render_flags(self) -> None:
        if not self._snapshot:
            return
        result = copy.deepcopy(self._snapshot)
        groups = result.get('groups') or []
        for group in groups:
            for member in group.get('members') or []:
                if member.get('profile_power') is not None:
                    member['power'] = member['profile_power']
                    member['power_source'] = '已查看资料'
                    continue
                power = self._power_cache.get(int(member.get('roleId') or 0))
                if power is not None and member.get('power') is None:
                    member['power'] = power
                    member['power_source'] = '本场缓存'
        rows = []
        for group in groups:
            members = sorted(group.get('members') or [], key=lambda m: -(m.get('power') or 0))
            rows.append({
                'title': f"{group.get('title') or '未命名阴司'}（{len(members)}人）",
                'power': self._short(group.get('power')),
                'members': [self._member_row(m) for m in members],
                'note': '',
                '_power': int(group.get('power') or 0),
            })
        rows.sort(key=lambda r: -r['_power'])
        source = result.get('source') or 'none'
        count = sum(len(r['members']) for r in rows)
        stamp = datetime.now().strftime('%H:%M:%S')
        subject = (f"{SOURCE_TEXT.get(source, source)} · {len(rows)}个阴司 / {count}人 · {stamp}"
                   + ('' if source == 'season_map' else '（战旗要等进入战场后才会下发）'))
        self.panel.set_flags(rows, subject)

    @staticmethod
    def _member_row(member: dict) -> dict:
        flag = member.get('flag') or '无'
        if member.get('flagLv'):
            flag = f"{flag} Lv{member['flagLv']}"
        notes = [n for n in (member.get('stateName') or '', member.get('note') or '') if n]
        if member.get('power_source'):
            notes.append('战力来源：' + member['power_source'])
        if member.get('stealth'):
            notes.append('隐身中')
        for key, label in (('season_power', '赛季战力'), ('total_power', '综合战力')):
            if member.get(key) is not None:
                notes.append(label + '：' + SeasonFeature._short(member[key]))
        return {'name': member.get('name') or ('#' + str(member.get('roleId'))),
                '_power': int(member.get('power') or 0),
                'power': SeasonFeature._short(member['power']) if member.get('power') is not None else '未下发',
                'flag': flag, 'note': ' · '.join(notes)}

    @staticmethod
    def _short(value) -> str:
        number = int(value or 0)
        if number >= 100000000:
            return f"{number / 100000000:.2f}亿"
        if number >= 10000:
            return f"{number / 10000:.1f}万"
        return str(number)

    @staticmethod
    def _describe(info) -> str:
        if not isinstance(info, dict):
            return str(info)
        if not info.get('ok'):
            return f"诊断失败：{info.get('message') or '未知原因'}"
        me = info.get('self') or {}
        constants = info.get('constants') or {}
        return ('战场：{map}　模块：{module}　warId={war}　角色{roles}/阴司{legions}/节点{buildings}/行军{moves}\n'
                '自己：{name}（{state}）战旗 {flag}　位置 {pos}　报名数据 {bt}\n'
                '配置：MarchSpeed={speed} 加速CD={cd}s 最小剩余={min}s 道具={item} 提前入场={pre}分钟').format(
            map='已打开' if info.get('map_ui') else '未打开', module='已初始化' if info.get('module') else '未初始化',
            war=info.get('war_id') or '-', roles=info.get('roles'), legions=info.get('legions'),
            buildings=info.get('buildings'), moves=info.get('move_infos'),
            name=me.get('name') or '-', state=me.get('stateName') or '-', flag=me.get('flag') or '无',
            pos=('%s,%s' % (me['position']['x'], me['position']['y'])) if me.get('position') else '-',
            bt=info.get('preview_btime_count'), speed=constants.get('MarchSpeed'), cd=constants.get('MarchSpeedUpCD'),
            min=constants.get('MarchSpeedUpMinTime'), item=constants.get('MarchSpeedUpItem') or '-',
            pre=constants.get('PreEnterMinutes'))

    # JS runs both realtime loops. These calls carry configuration/events only.

    async def _sync_automation(self, bloodmoon: dict) -> None:
        epoch = self._config_epoch
        payload = {'enabled': bool(bloodmoon.get('enabled')),
                   'control_ack': self._overlay_control_seq,
                   'attack': dict(bloodmoon.get('attack') or {}),
                   'speed_up': dict(bloodmoon.get('speed_up') or {})}
        payload["profile"] = bloodmoon.get("profile", "semi")
        payload["power_role"] = bloodmoon.get("power_role", "")
        payload["farm"] = dict(bloodmoon.get("farm") or {})
        payload["relations"] = active_relations(bloodmoon.get("relations"))
        payload["auto"] = {**dict(bloodmoon.get("auto") or {}),
                           "gold_reserve": int(self.store.snapshot("ui")["ui"].get("gold_reserve", 8000))}
        # Preserve the old on-disk key while promoting execution to a global runtime setting.
        payload["execution"] = payload["attack"].get("mode", "event")
        # Legacy display-only fields are not sent to the game loop.
        payload['attack'] = {k: payload['attack'][k] for k in
            ('enabled','mode','lead_ms','dynamic_lead','interval_ms','power_limit','max_battles','lowest_power_first',
             'calibrate','shot_gap_ms','barrier_arrival_ms','barrier_battle_ms','barrier_guard_ms','win_rate',
             'auto_tune','adaptive_shots')
            if k in payload['attack']}
        payload['speed_up'] = {k: payload['speed_up'][k] for k in
            ('enabled','interval_seconds','max_times') if k in payload['speed_up']}
        key = json.dumps(payload, sort_keys=True)
        async with self._automation_lock:
            if epoch != self._config_epoch or self.state.closing:
                return
            if key != self._automation_config:
                result = await self.transport.season_call('automationConfigure',
                    dict(payload, controller=self._controller_id, revision=epoch, after_seq=self._event_cursor,stream_id=self._event_stream))
                if not isinstance(result, dict) or result.get('ok') is not True:
                    raise RuntimeError('JS自动循环配置未确认')
                if epoch != self._config_epoch:
                    return
                self._automation_config = key
                self._next_events = time.monotonic() + 1
                self._display_automation(result)
            elif time.monotonic() >= self._next_events:
                self._next_events = time.monotonic() + 1
                result = await self.transport.season_call('automationEvents', {'after_seq': self._event_cursor,'stream_id':self._event_stream})
                if epoch == self._config_epoch and isinstance(result, dict) and result.get('ok'):
                    self._display_automation(result)

    async def drain_events(self) -> None:
        """停止后把游戏里还没取走的最后一批事件写进日志。"""
        try:
            while True:
                before = self._event_cursor
                result = await self.transport.season_call(
                    'automationEvents', {'after_seq': before, 'stream_id': self._event_stream})
                if not isinstance(result, dict) or not result.get('ok'):
                    return
                self._log_events(result)
                if not result.get('events') or self._event_cursor <= before:
                    return
        except Exception as exc:
            LOG.warning('停止后读取剩余血月事件失败：%s', exc)

    def _log_events(self, result: dict) -> None:
        for event in result.get('events') or []:
            if int(event.get('seq') or 0) > self._event_cursor:
                detail=event.get('detail')
                if event.get('kind')=='debug_trace' and isinstance(detail,dict) and detail.get('step')=='branch.stop':
                    values=detail.get('values') or {}
                    if values.get('status')=='unavailable' and values.get('message') in (
                        '当前没有自己的战场角色','当前没有自己的战场角色（可能还未入场）'):
                        continue
                level = {'DEBUG':logging.DEBUG,'INFO':logging.INFO,'WARNING':logging.WARNING,'ERROR':logging.ERROR}.get(event.get('level'),logging.INFO)
                LOG.log(level,'血月JS事件：%s game_at_ms=%s seq=%s %s',
                        event.get('kind'),event.get('at'),event.get('seq'),detail)
                line = _hp_line(event.get('kind'), detail)
                if line:
                    self.panel.add_hp_record(line)
        if result.get('dropped'):
            LOG.warning('血月事件缓冲已覆盖 %s 条较早事件', result['dropped'])
        self._event_cursor = int(result.get('cursor') or self._event_cursor)

    def _display_automation(self, result: dict) -> None:
        battle_live=result.get('battle_live') is True
        if self._battle_live and not battle_live and getattr(self,'voice',None) is not None:
            self.voice.reset()
        self._battle_live=battle_live
        scan_ready=result.get('scan_ready') is True
        if scan_ready!=self._scan_ready:
            self._scan_ready=scan_ready
            self._next_probe=0.0
            if not scan_ready:
                self._power_epoch+=1
                self._snapshot=None
                self._power_cache.clear()
                if self._probing:
                    self.panel.set_flags([], '等待进入血月战场，入场后自动读取战旗')
        stream = result.get('stream_id')
        if stream is not None and stream != self._event_stream:
            self._event_stream = stream
            self._event_cursor = 0
            self._overlay_control_seq = 0
        role, power = result.get("self_id"), result.get("self_power")
        if type(role) is int and role > 0 and type(power) is int and 0 < power <= BLOODMOON_POWER_MAX:
            cfg = self.store.snapshot()["bloodmoon"]
            key = str(role)
            if cfg.get("power_role") != key or not cfg["attack"]["power_limit"]:
                legacy = cfg["attack"]["power_limit"] if not cfg.get("power_role") else 0
                limit = cfg.get("power_limits", {}).get(key) or legacy or power
                self.store.set_bloodmoon({"power_role": key, "power_limits": {key: limit},
                                          "attack": {"power_limit": limit}})
        controls = result.get('overlay_controls') or {}
        sequence = controls.get('seq')
        if type(sequence) is int and sequence > self._overlay_control_seq:
            patch = {}
            for section, fields in (('attack', ('enabled', 'lowest_power_first')), ('speed_up', ('enabled',)),
                                    ('farm', ('enabled', 'march', 'escape'))):
                source = (controls.get('patch') or {}).get(section) or {}
                values = {key: source[key] for key in fields if type(source.get(key)) is bool}
                if values:
                    patch[section] = values
            auto = (controls.get('patch') or {}).get('auto') or {}
            values = {key: auto[key] for key in ('seek', 'avoid', 'revive', 'speed', 'storm') if type(auto.get(key)) is bool}
            values.update({key: auto[key] for key in ('pill_limit', 'min_energy') if type(auto.get(key)) is int})
            if auto.get('low_energy') in ('rebirth', 'crash'):
                values['low_energy'] = auto['low_energy']
            if values:
                patch['auto'] = values
            previous = self._overlay_control_seq
            self._overlay_control_seq = sequence
            try:
                if patch:
                    self.store.set_bloodmoon(patch)
                    LOG.info('血月悬浮窗设置已同步：seq=%s，%s', sequence, patch)
            except Exception:
                self._overlay_control_seq = previous
                raise
        self._log_events(result)
        self._battles = int(result.get('battles') or 0)
        self.panel.set_attack_status(result.get('attack_status') or 'JS循环已配置')
        self.panel.set_targets(result.get('march_target'), result.get('strike'))
        auto = result.get('auto')
        if auto:
            self.panel.auto_status.setText(f"{auto.get('status') or ''}；复活丹 {auto.get('pills_used', 0)}/{auto.get('pill_limit', 0)}"
                                           + ("；已到上限，等待手动复活或悬浮窗 +10" if auto.get('manual') else '')
                                           + _rank_text(auto.get('rank')))
        self.panel.set_speed_status(result.get('speed_status') or 'JS循环已配置')
        latency = result.get('attack_latency') or {}
        count = int(latency.get('sample_count') or 0)
        lead = int(result.get('effective_lead_ms') or 0)
        if result.get('legions'):
            self.panel.set_legions(result.get('legions'))
        timing = result.get('timing') or {}
        if result.get('calibrate') and timing.get('challenge'):
            self.panel.attack_latency_status.setText(_timing_text(timing))
        elif count:
            self.panel.attack_latency_status.setText(
                f"RTT/2：{float(latency.get('mean_one_way_ms') or 0):.1f}ms；近10秒 {count} 个回包；实际提前量 {lead}ms")
        else:
            self.panel.attack_latency_status.setText(f'RTT/2：暂无回包样本；实际提前量 {lead}ms')
