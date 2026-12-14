"""Queued water-flag alerts; synthesis never runs on the battlefield hot path."""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import threading
import time
from collections import deque

from .voice_config import alert_fragments, generation_fragments, compact_alert
from .voice_audio import ClipCache, play, audio_profile
from .voice_runtime import speak, check_server

LOG = logging.getLogger('plugin_manager')
# 2026-12-14 用户决定：语音辅助永久隐藏关闭（它按需拉本阴司名单等）。界面不再显示，开关一律视为关闭。
VOICE_DISABLED = True


class VoiceFeature:
    def __init__(self, transport, state, panel, store, season):
        self.transport, self.state, self.panel, self.store, self.season = transport, state, panel, store, season
        self.cache = ClipCache(store.path.parent / 'voice_cache')
        self._monitor_task = self._speaker_task = self._manual_task = None
        self._auto_stop = threading.Event()
        self._manual_stop = threading.Event()
        self._tasks = set()
        self._retiring_auto = set()
        self._testing = False
        self._read_lock = asyncio.Lock()
        self._pending = deque()
        self._queued = set()
        self._spoken = set()
        self._failed_until = {}
        self._scope = None
        self._session = None
        self._log_states = {}
        self._profile = copy.deepcopy(store.snapshot()['voice'])
        store.changed.connect(self._changed)
        panel.requested.connect(self.request)

    def _report(self, stage, details, *, every=None, minimum=0, level=logging.INFO):
        if not LOG.isEnabledFor(level):
            return
        encoded = json.dumps(details, ensure_ascii=False, sort_keys=True, default=str)
        now = time.monotonic()
        previous = self._log_states.get(stage)
        if previous and (now-previous[1] < minimum or
                         (encoded == previous[0] and (every is None or now-previous[1] < every))):
            return
        self._log_states[stage] = (encoded, now)
        LOG.log(level, '血月语音[%s] %s', stage, encoded)

    def _track(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def enabled(self):
        if VOICE_DISABLED:
            return False
        config = self.store.snapshot()
        bloodmoon = config.get('bloodmoon') or {}
        return bool(self.state.installed and not self.state.closing and bloodmoon.get('enabled') and
                    (bloodmoon.get('voice_assist') or {}).get('enabled'))

    def _changed(self, config):
        profile = config.get('voice')
        if self._profile != profile:
            self.reset()
            self.cancel_manual()
            self._profile = copy.deepcopy(profile)
        if not self.enabled():
            self.reset()

    def poll(self, config):
        self._changed(config)
        battle = config.get('bloodmoon') or {}
        self._report('开关', dict(master=bool(battle.get('enabled')),
            voice=bool((battle.get('voice_assist') or {}).get('enabled')),
            connected=bool(self.state.installed), closing=bool(self.state.closing),
            engine=config['voice']['engine'], output=config['voice']['output_device'],
            reason='enabled' if self.enabled() else '语音开关/总开关未开，或游戏未连接；不启动语音'))
        if not self.enabled():
            return
        self._retiring_auto = {task for task in self._retiring_auto if not task.done()}
        if self._retiring_auto or self._testing:
            return
        if self._session != self.state.installed:
            self.reset()
            self._session = self.state.installed
        if self._monitor_task is None or self._monitor_task.done():
            LOG.info('血月语音[启动] 等待血月地图；地图打开后读取战场并检查水旗潜行')
            self._auto_stop = threading.Event()
            self._monitor_task = self._track(self._monitor())
            self._speaker_task = self._track(self._speak_queue())

    def reset(self, *, clear=True):
        if self._pending or any(task and not task.done() for task in (self._monitor_task,self._speaker_task)):
            LOG.info('血月语音[停止] 取消监测及播放，清空待播=%s；clear=%s', len(self._pending), clear)
        self._auto_stop.set()
        for task in (self._monitor_task, self._speaker_task):
            if task and not task.done():
                self._retiring_auto.add(task)
                task.cancel()
        self._monitor_task = self._speaker_task = None
        self._pending.clear(); self._queued.clear(); self._failed_until.clear()
        if clear:
            self._spoken.clear()
            self._scope = self._session = None

    def cancel_manual(self):
        self._manual_stop.set()
        if self._manual_task and not self._manual_task.done():
            self._manual_task.cancel()

    def request(self, op, args):
        LOG.info('血月语音[手动操作] op=%s', op)
        if self.state.closing:
            return
        if VOICE_DISABLED and op != 'stop':
            self.panel.set_status('语音辅助已永久停用')
            return
        if op == 'stop':
            self.cancel_manual()
            return
        if self._manual_task and not self._manual_task.done():
            self.panel.set_status('正在处理上一项语音操作，请先停止')
            return
        self._manual_stop = threading.Event()
        self._testing = op in ('test', 'test_roster')
        self._manual_task = self._track(self._manual(op, args))

    async def _manual(self, op, args):
        self.panel.set_busy(True)
        try:
            config = self.store.snapshot()['voice']
            if op == 'check':
                result = await check_server(config)
                self.panel.set_status('Qwen 服务已就绪：Faster 1.7B，可流式播报' if result.get('ready') else
                    'Qwen 服务已连接，尚未就绪：' + (result.get('error') or '模型正在加载；当前使用 Windows 兜底'))
            elif op == 'generate':
                if config['engine'] != 'edge_cache':
                    raise RuntimeError('当前引擎直接播报整句，无需预生成；如需使用缓存请选择 Edge 缓存模式')
                if not self.state.installed:
                    raise RuntimeError('请先连接游戏，再拉取本阴司成员')
                session = self.state.installed
                await self.season._ensure_injected()
                result = await self.transport.season_call('voiceRoster')
                if self.state.installed != session or self.state.closing:
                    raise RuntimeError('游戏会话已变化，请重试')
                if not isinstance(result, dict) or result.get('ok') is not True:
                    raise RuntimeError((result or {}).get('message', '读取本阴司成员失败'))
                roster = result['members']
                self.panel.set_roster(roster)
                fragments = generation_fragments(config, roster, result['places'])
                self.panel.set_status('正在检查本地语音缓存…')
                missing = await asyncio.to_thread(lambda: [f for f in fragments if not self.cache.exists(f, config)])
                reused = len(fragments) - len(missing)
                profile = audio_profile(config)
                LOG.info('语音预生成缓存检查：音色=%s；音调=%s；语速=%s；共=%s；复用=%s；需生成=%s；缓存目录=%s',
                         profile['voice'], profile['pitch'], profile['rate'], len(fragments), reused, len(missing), self.cache.root)
                generated = 0
                for index, fragment in enumerate(missing, 1):
                    if self.state.installed != session or self.state.closing:
                        raise RuntimeError('预生成期间游戏会话发生变化；已完成缓存保留，请重新拉取成员')
                    self.panel.set_status(f'已复用 {reused} 段；新增生成 {index}/{len(missing)}：{fragment[1]} '
                                          f'（音调 {profile["pitch"]:+d} Hz，语速 {profile["rate"]:+d}%）')
                    await self.cache.ensure(fragment, config)
                    generated += 1
                # Runtime data belongs in the cache, never plugins.json.
                manifest = dict(account=result['account'], members=roster, places=result['places'], profile=profile)
                folder = self.cache.root
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / 'roster.json'
                temporary = path.with_suffix('.tmp')
                temporary.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
                temporary.replace(path)
                self.panel.set_status(f'预生成完成：本阴司 {len(roster)} 人，共 {len(fragments)} 段，复用 {reused} 段，新增 {generated} 段；战场播报本地拼接')
            elif op in ('test', 'test_roster'):
                events = [args]
                session = None
                if op == 'test_roster':
                    if not self.state.installed:
                        raise RuntimeError('请先连接游戏，再测试本阴司成员')
                    session = self.state.installed
                    self.panel.set_status('正在拉取本阴司成员，准备按模板轮播…')
                    await self.season._ensure_injected()
                    result = await self.transport.season_call('voiceRoster')
                    if self.state.installed != session or self.state.closing:
                        raise RuntimeError('游戏会话已变化，已停止成员测试')
                    if not isinstance(result, dict) or result.get('ok') is not True:
                        raise RuntimeError(result.get('message', '读取本阴司成员失败') if isinstance(result, dict) else '读取本阴司成员失败')
                    roster = result.get('members') or []
                    if not roster:
                        raise RuntimeError('本阴司成员名单为空，无法进行轮播测试')
                    self.panel.set_roster(roster)
                    events = [dict(args, player_id=str(member['id']), player_name=str(member['name'])) for member in roster]
                # Never overlap the test with a battlefield alert.
                self.reset(clear=False)
                if self._retiring_auto:
                    await asyncio.gather(*self._retiring_auto, return_exceptions=True)
                for index, event in enumerate(events, 1):
                    if self._manual_stop.is_set():
                        raise asyncio.CancelledError()
                    if session is not None and (self.state.installed != session or self.state.closing):
                        raise RuntimeError('游戏会话已变化，已停止成员测试')
                    prefix = f'成员测试 {index}/{len(events)}（{event["player_name"]}）' if session is not None else '测试播报'
                    text = await self._test_event(event, config, prefix)
                self.panel.set_status(f'成员轮播测试完成：共 {len(events)} 人，已逐人按模板播报' if session is not None else '测试完成：' + text)
        except asyncio.CancelledError:
            self.panel.set_status('已停止测试或预生成，已完成的缓存保留')
            raise
        except Exception as exc:
            LOG.exception('语音操作失败：%s', op)
            self.panel.set_status('语音操作失败：' + str(exc))
        finally:
            self._testing = False
            self.panel.set_busy(False)

    async def _test_event(self, event, config, prefix):
        fragments, text = alert_fragments(event, config)
        LOG.info('血月语音[测试] %s engine=%s output=%s text=%s',prefix,config['engine'],config['output_device'],text)
        self.panel.set_status(prefix + '：准备语音：' + text)
        if config['engine'] == 'edge_cache':
            for fragment in fragments:
                await self.cache.ensure(fragment, config)
            pcm = await asyncio.to_thread(self.cache.assemble, fragments, config)
            self.panel.set_status(prefix + '：' + text)
            await play(pcm, config, self._manual_stop)
        else:
            await speak(text, config, self._manual_stop,
                        status=lambda message: self.panel.set_status(prefix + '：' + message))
        if self._manual_stop.is_set():
            raise asyncio.CancelledError()
        return text

    async def _read(self):
        async with self._read_lock:
            result = await self.transport.season_call('voiceSnapshot')
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise RuntimeError((result or {}).get('message', '战场语音数据读取失败'))
        if result.get('map_ui') is not True:
            return dict(result, scope='', events=[], march_keys=[])
        return result

    def _event(self, row):
        # Current map planPower[0] excludes flags; reuse the public scan only if absent.
        cache = self.season._power_cache
        members = [dict(member, power=member.get('power') if member.get('power') is not None else cache.get(int(member['id'])))
                   for member in row.get('members') or []]
        if not members or any(member['power'] is None for member in members):
            raise RuntimeError('驻守玩家基础战力尚未下发')
        member = max(members, key=lambda m: (m['power'], -int(m['id'])))
        power = row.get('power') if row.get('power') is not None else cache.get(int(row['enemy_id']))
        if power is None:
            raise RuntimeError('敌方基础战力尚未下发')
        return dict(row, power=power, player_id=member['id'], player_name=member['name'],
                    friendly_count=len(members), friendly_max_power=member['power'])

    def _stronger(self, event, stage):
        allowed = event['power'] > event['friendly_max_power']
        if not allowed:
            LOG.info('血月语音[战力跳过] key=%s stage=%s enemy_power=%s friendly_max_power=%s player=%s；敌方战力未高于我方最高驻守者',
                     event.get('key'),stage,event['power'],event['friendly_max_power'],event['player_name'])
        return allowed

    async def _monitor(self):
        try:
            while self.enabled():
                try:
                    snapshot = await self._read()
                    diagnostics = snapshot.get('diagnostics') or {}
                    if diagnostics.get('reason') == 'map_closed':
                        self._report('等待地图', {'map_ui': False}, level=logging.DEBUG)
                    else:
                        self._report('扫描', dict(map_ui=snapshot.get('map_ui'),scope=snapshot.get('scope'),
                            candidates=len(snapshot.get('events') or []),queued=len(self._pending),spoken=len(self._spoken),
                            diagnostics=diagnostics or {'reason':'游戏脚本未返回筛选统计，请确认已重载最新脚本'}), minimum=5, level=logging.DEBUG)
                    scope = snapshot.get('scope')
                    if self._scope != scope:
                        LOG.info('血月语音[场景变化] %s -> %s；停止旧播报并清空队列', self._scope, scope)
                        self._auto_stop.set()
                        self._auto_stop = threading.Event()
                        self._scope = scope
                        self._pending.clear(); self._queued.clear(); self._spoken.clear(); self._failed_until.clear()
                    active = {row['key'] for row in snapshot.get('events') or []}
                    self._spoken.intersection_update(snapshot.get('march_keys', active))
                    self._failed_until = {k: v for k, v in self._failed_until.items() if k in active}
                    comparison = dict(stronger=0,not_stronger=0,unknown_power=0,samples=[])
                    for row in snapshot.get('events') or []:
                        key = row['key']
                        try:
                            event = self._event(row)
                        except RuntimeError as exc:
                            comparison['unknown_power'] += 1
                            if len(comparison['samples']) < 5:
                                comparison['samples'].append(dict(key=key,reason=str(exc)))
                            continue
                        stronger = event['power'] > event['friendly_max_power']
                        comparison['stronger' if stronger else 'not_stronger'] += 1
                        if len(comparison['samples']) < 5:
                            comparison['samples'].append(dict(key=key,enemy_power=event['power'],
                                friendly_max_power=event['friendly_max_power'],player=event['player_name'],allowed=stronger))
                        if not stronger:
                            continue
                        if key not in self._queued and key not in self._spoken and time.monotonic() >= self._failed_until.get(key, 0):
                            self._pending.append((scope, key)); self._queued.add(key)
                            LOG.info('血月语音[入队] key=%s enemy=%s place=%s%s guards=%s queue=%s remaining_ms=%s',
                                key,row.get('enemy_id'),row.get('place_name'),row.get('place_number'),
                                [(m.get('id'),m.get('name'),m.get('power')) for m in row.get('members') or []],len(self._pending),
                                row.get('arrive_at',0)-snapshot.get('server_now',0))
                    self._report('战力比较',comparison,minimum=5,level=logging.DEBUG)
                except Exception as exc:
                    self._report('扫描失败', dict(error=str(exc)), every=30, minimum=5, level=logging.WARNING)
                    # Failed snapshots must not authorize playing stale queued entries.
                    self._pending.clear(); self._queued.clear()
                    self.panel.set_status('语音辅助等待战场数据：' + str(exc))
                await asyncio.sleep(.5)
        except asyncio.CancelledError:
            raise
        finally:
            if self._monitor_task is asyncio.current_task():
                self._auto_stop.set()

    def _batch_events(self, snapshot, entries):
        rows = {row['key']: row for row in snapshot.get('events') or []}
        events = []
        for scope, key in entries:
            if not self.enabled() or snapshot.get('scope') != scope or key in self._spoken:
                continue
            row = rows.get(key)
            if row is None:
                LOG.info('血月语音[跳过] key=%s；地图或事件已失效',key)
                continue
            try:
                event = self._event(row)
                if self._stronger(event, '合并复查'):
                    events.append(event)
            except RuntimeError as exc:
                self._failed_until[key] = time.monotonic()+10
                LOG.warning('血月语音[跳过] key=%s；%s',key,exc)
        return events

    def _batch_text(self, events, config):
        return compact_alert(events) if len(events)>1 else alert_fragments(events[0],config)[1]

    async def _speak_queue(self):
        try:
            while self.enabled():
                if not self._pending or self._testing:
                    await asyncio.sleep(.05)
                    continue
                entries = list(self._pending)
                self._pending.clear()
                requeued = set()
                try:
                    snapshot = await self._read()
                    events = self._batch_events(snapshot,entries)
                    if not events:
                        continue
                    config = self.store.snapshot()['voice']
                    # Keep a location together even if several attackers target it.
                    groups = {}
                    for event in events:
                        location=(event['place_name'],str(event['place_number']))
                        groups.setdefault(location,[]).append(event)
                    selected=[];full=False
                    for group in groups.values():
                        if full or (selected and len(self._batch_text(selected+group,config))>500):
                            full=True;requeued.update(e['key'] for e in group)
                        else:
                            selected.extend(group)
                    selected_keys={e['key'] for e in selected}
                    selected_entries=[entry for entry in entries if entry[1] in selected_keys]
                    text=self._batch_text(selected,config)
                    compact=len(selected)>1
                    pcm=None
                    if config['engine']=='edge_cache' and not compact:
                        fragments,_=alert_fragments(selected[0],config)
                        pcm=await asyncio.to_thread(self.cache.assemble,fragments,config)
                    fresh=self._batch_events(await self._read(),selected_entries)
                    if not fresh:
                        continue
                    if {e['key'] for e in fresh}!=selected_keys or self._batch_text(fresh,config)!=text:
                        LOG.info('血月语音[重新排队] events=%s；危险地点或驻守成员变化',sorted(selected_keys))
                        requeued.update(e['key'] for e in fresh)
                        continue
                    stop = self._auto_stop
                    self.panel.set_status(f'战场播报（合并 {len(fresh)} 条）：'+text)
                    LOG.info('血月水旗语音：事件=%s；compact=%s；%s',sorted(selected_keys),compact,text)
                    if pcm is not None:
                        await play(pcm, config, stop)
                        played = True
                    else:
                        async def before_play():
                            latest=self._batch_events(await self._read(),selected_entries)
                            return bool(latest) and {e['key'] for e in latest}==selected_keys and self._batch_text(latest,config)==text
                        # Legacy fragments cannot form a new summary phrase. Use
                        # Windows for that batch, without requiring pre-generation.
                        runtime_config=dict(config,engine='windows') if config['engine']=='edge_cache' else config
                        played = await speak(text, runtime_config, stop, before_play=before_play,
                                             status=self.panel.set_status)
                    if played and not stop.is_set():
                        self._spoken.update(selected_keys)
                        LOG.info('血月语音[完成] events=%s；已完成本地播放，剩余队列=%s',sorted(selected_keys),len(self._pending))
                    else:
                        LOG.info('血月语音[中止] events=%s；已停止或首段前复查失效',sorted(selected_keys))
                except asyncio.CancelledError:
                    requeued.clear()
                    raise
                except Exception as exc:
                    for _,key in entries:self._failed_until[key]=time.monotonic()+10
                    LOG.warning('血月语音未播放：事件=%s；%s',[key for _,key in entries],exc)
                    self.panel.set_status('血月语音未播放：' + str(exc))
                finally:
                    if not self.enabled():requeued.clear()
                    for entry in reversed(entries):
                        if entry[1] in requeued:self._pending.appendleft(entry)
                        else:self._queued.discard(entry[1])
        except asyncio.CancelledError:
            raise

    async def close(self):
        self.reset()
        self.cancel_manual()
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
