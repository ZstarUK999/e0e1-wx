"""日常任务调度：任务处理器、到期时间、优先级选择与一次执行的收尾。

只回答"下一个该跑谁"，不关心游戏怎么连上。
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
import uuid
from datetime import datetime, timedelta

from package.daily_tasks.challenge_training import LOCAL_CHALLENGES, run_training
from package.daily_tasks.config import parse_config
from package.daily_tasks.energy import EnergyTask
from package.daily_tasks.boss_daily import BossDailyTask
from package.daily_tasks.pve_daily import PveDailyTask
from package.daily_tasks.gate_drill import GateDrillTask
from package.daily_tasks.scheduler import BEIJING, ExecutionUncertain, RetryableTaskError, TaskContext
from package.daily_tasks.offline_reward import OfflineRewardTask
from package.daily_tasks.free_summon import FreeSummonTask
from package.daily_tasks.pet_hatch import PetHatchTask
from package.daily_tasks.pet_fodder import PAD_FILE, PetFodderTask
from package.daily_tasks.arena import ArenaTask
from package.daily_tasks.routine import RoutineTask
from package.daily_tasks.tombs import TombCycleTask, TombFillTask, TombRaidTask
from package.daily_tasks.tomb_history import TombRaidHistory
from package.plugin_manager.resident import ResidentGame

from .auction import AuctionPrepareTask
from .desktop_notify import notify
from .feature_flags import AUCTION_TASKS, task_enabled
from .transport import TARGET_APPID

LOG = logging.getLogger('plugin_manager')


class AutomationScheduler:
    def __init__(self, transport, state, view):
        self.transport = transport
        self.state = state
        self.view = view
        self.running = False
        self.run_id = ""
        self.stopping = False
        self.operation = None
        self._config_source = None
        self._parsed_config = None
        self._configuration_issues = {}
        self._handlers = {}
        self._task_due = {}
        self._active_task = None
        self.home_warning = ''
        self._raid_history = TombRaidHistory(self.view.store.path.with_name('tomb_raid_history.json'))
        self._reset_handlers()

    # ── 任务处理器 ──

    def _reset_handlers(self) -> None:
        game = ResidentGame(self.transport)
        progress_path = self.view.store.path.with_name('daily-progress.json')
        candidates = {
            'energy': lambda: EnergyTask(game, None),
            'boss_daily': lambda: BossDailyTask(game, progress_path.parent / 'boss-daily'),
            'pve_daily': lambda: PveDailyTask(game, progress_path.parent / 'pve-daily'),
            # 日常扩展节点共用一份按天缓存的完成记录。
            'routine_market': lambda: RoutineTask(game, 'market', progress_path),
            'routine_fixed': lambda: RoutineTask(game, 'fixed', progress_path),
            # 巅峰斗法的设置保存在「定时斗法」面板，阴司日常执行时现取。
            'routine_legion': lambda: RoutineTask(game, 'legion', progress_path, extra_params=self._arena_params,
                                                  contrib_recorder=self._contrib_recorder()),
            'offline_reward': lambda: OfflineRewardTask(game),
            'arena': lambda: ArenaTask(game),
            'free_summon': lambda: FreeSummonTask(game),
            'pet_hatch': lambda: PetHatchTask(game),
            'pet_fodder': lambda: PetFodderTask(game, progress_path.parent / PAD_FILE),
        }
        for kind in ('sanshi', 'artifact'):
            candidates[kind + '_tombs'] = lambda kind=kind: TombCycleTask(game, kind)
            candidates[kind + '_raid'] = lambda kind=kind: TombRaidTask(game, kind, history=self._raid_history)
            candidates[kind + '_fill'] = lambda kind=kind: TombFillTask(game, kind)
        # 构建期关掉的任务不注册处理器，pick() 自然也不会挑中它们。
        self._handlers = {key: factory() for key, factory in candidates.items() if task_enabled(key)}
        for key, page in AUCTION_TASKS.items():
            panel = getattr(self.view, 'pages', {}).get(page)
            if task_enabled(key) and panel is not None:
                self._handlers[key] = AuctionPrepareTask(self.transport, panel)
        self._task_due = {key: 0.0 for key in self._handlers}

    def reset_handlers(self) -> None:
        """新会话：丢弃旧处理器，到期时间也一并重置。"""
        self._reset_handlers()

    @property
    def capabilities(self) -> set[str]:
        return set(self._handlers)

    @property
    def active(self) -> str | None:
        return self._active_task

    @property
    def busy(self) -> bool:
        return self.operation is not None and not self.operation.done()

    def handle(self, task_id):
        return self._handlers.get(task_id)

    # ── 启停 ──

    def set_automation(self, running: bool) -> None:
        """会话级启停；不持久化，插件重启后默认停止。"""
        if running == self.running:
            return
        if running:
            if self.state.closing or not self.state.installed:
                LOG.info('自动化未启动：%s', '插件正在关闭' if self.state.closing else '尚未注入目标游戏')
                self.view.set_automation_running(False)
                return
            if self.state.blocked:
                LOG.info('自动化未启动：当前会话已暂停，%s', self.state.blocked)
                self.view.set_automation_running(False)
                return
            if self.busy:
                self.view.set_automation_running(False)
                return
            self.stopping = False
            self.run_id = uuid.uuid4().hex
            self.home_warning = ''
            self.running = True
            self.state.stop_operation = False
            # 重新启动视为新一轮：清掉上次留下的等待/重试时间，按优先级从头排（黄泉集市最先）。
            # 当天已完成的小项由 daily-progress 缓存跳过，不会重复执行。
            self._task_due = {key: 0.0 for key in self._task_due}
            LOG.info('日常自动化已启动')
        else:
            self.running = False
            self.stopping = True
            self.state.stop_operation = True
            LOG.info('日常自动化已停止，等待当前操作安全收尾')
            if not self.busy:
                self.view.set_operation_running(True)
                self.operation = asyncio.create_task(self._finish_stopping())
        self.view.set_automation_running(self.running)

    async def _return_home_after_stop(self):
        if not self.state.installed or self.state.blocked or not self.transport.connected:
            return
        try:
            await self.transport.wait_idle()
            await self.transport.call('home')
            LOG.info('日常托管已结束，已确认返回游戏主界面')
            self.view.action_label.setText('托管已结束，已返回游戏主界面')
            return True
        except Exception as exc:
            LOG.warning('托管已停止，返回主界面尚未确认：%s', exc)

    async def _finish_stopping(self):
        try:
            await self._return_home_after_stop()
        finally:
            self.stopping = False
            self.view.set_operation_running(False)

    # ── 选择 ──

    def _contrib_recorder(self):
        """阴司日常每天记一次成员贡献，存到阴司透视的「每日贡献」。"""
        panel = getattr(self.view, 'pages', {}).get('legion')
        if panel is None or not hasattr(self.transport, 'legion_read'):
            return None

        async def record() -> int:
            session = self.state.installed
            data = await self.transport.legion_read('own')
            if not data or self.state.closing or session != self.state.installed:
                return 0
            platform = getattr(self.transport, 'platform_name', None) or getattr(self.transport, 'channel', None) or 'wechat'
            panel.accept(dict(data, roster_platform=platform), show=panel.selected in (None, str(data['id'])))
            return panel.contrib.store.record(data)
        return record

    def _arena_params(self) -> dict:
        """「定时斗法」面板里保存的巅峰斗法参数；只取巅峰相关的键。"""
        task = self.view.store.snapshot()['daily']['tasks'].get('arena') or {}
        params = task.get('params') or {}
        keys = ('cross_arena_excluded_ids', 'skip_same_legion', 'cross_arena_lead_minutes', 'cross_arena_buy_tickets')
        boss = self.view.store.snapshot()['daily']['tasks'].get('boss_daily') or {}
        return {**{key: params[key] for key in keys if key in params},
                'full_shipping': bool(boss.get('enabled') and boss['params'].get('ship'))}

    def daily_config(self):
        raw=self.view.store.snapshot()['daily']
        if raw!=self._config_source:
            previous = self._parsed_config
            self._parsed_config=parse_config(raw)
            self._config_source=raw
            issues = {}
            for key, task in self._parsed_config.tasks.items():
                old_task = previous.tasks.get(key) if previous is not None else None
                if old_task is not None and (old_task.params != task.params or old_task.schedule != task.schedule):
                    self._task_due[key] = 0.0
                check = getattr(self._handlers.get(key), 'configuration_issue', None)
                issue = check(task.params) if task.enabled and check else ''
                if issue:
                    issues[key] = issue
                    if self._configuration_issues.get(key) != issue:
                        LOG.info('任务跳过：%s，%s；配置完成后自动恢复', task.name, issue)
                        panel = getattr(self.view, 'task_panels', {}).get(key)
                        if panel:
                            panel.runtime_message.setText(issue)
                elif key in self._configuration_issues:
                    self._task_due[key] = 0.0
            self._configuration_issues = issues
        return self._parsed_config

    def next_check(self, now: datetime) -> dict | None:
        """下一次调度检查：包含单项延迟和每日时间窗，不承诺届时一定有可执行目标。"""
        parsed = self.daily_config()
        clock = time.monotonic()
        candidates = []
        for key, task in parsed.tasks.items():
            if not task.enabled or key not in self._handlers or key in self._configuration_issues:
                continue
            delay = max(0.0, self._task_due.get(key, 0) - clock)
            if key in AUCTION_TASKS:
                handler = self._handlers[key]
                remaining = handler.seconds_to_open()
                if remaining is None or remaining <= 0 or handler.prepared_open == handler.panel.next_open:
                    continue
                delay = max(delay, remaining - 60)
            when = now + timedelta(seconds=delay)
            if task.schedule.kind == 'daily_window':
                start, end = task.schedule.start, task.schedule.end
                current = when.time().replace(tzinfo=None)
                if current < start:
                    when = datetime.combine(when.date(), start, now.tzinfo)
                elif current > end:
                    when = datetime.combine(when.date() + timedelta(days=1), start, now.tzinfo)
                delay = max(0.0, (when - now).total_seconds())
            candidates.append((delay, task.priority, key, task.name))
        if not candidates:
            return None
        delay, _, key, name = min(candidates)
        return {'task_id': key, 'name': name, 'delay_seconds': delay}

    def pick(self, now: datetime) -> str | None:
        """按优先级挑一个到期任务；时间窗任务还要落在窗口内。"""
        parsed = self.daily_config()
        candidates = []
        clock = time.monotonic()
        auction_due = []
        reserved = False
        for key in AUCTION_TASKS:
            handler = self._handlers.get(key)
            if handler is None:
                continue
            if handler.panel.running:
                return None
            remaining = handler.seconds_to_open()
            # 面板已预约本场：开拍前1分钟起由拍卖接管界面，即使未开启“定时拍卖准备”也不再启动其他任务。
            if getattr(handler.panel, 'waiting', False) and remaining is not None and remaining <= 60:
                return None
            if not parsed.tasks[key].enabled:
                continue
            if remaining is not None and 0 < remaining <= 60:
                reserved = True
                if handler.prepared_open != handler.panel.next_open and clock >= self._task_due[key]:
                    auction_due.append((remaining, key))
            if handler.panel.auction_visible and clock < handler.hold_until:
                reserved = True
        if auction_due:
            return min(auction_due)[1]
        if reserved:
            return None
        for key, task in parsed.tasks.items():
            if key in AUCTION_TASKS or not task.enabled or key not in self._handlers or key in self._configuration_issues or clock < self._task_due.get(key, 0):
                continue
            if task.schedule.kind == 'daily_window' and not task.schedule.start <= now.time().replace(tzinfo=None) < task.schedule.end:
                continue
            candidates.append(task)
        if not candidates:
            return None
        selected = min(candidates, key=lambda task: (task.priority, self._task_due.get(task.task_id, 0), task.task_id))
        return selected.task_id

    # ── 执行 ──

    def begin(self, task_id: str, *, manual: bool = False) -> None:
        if self.state.closing or not self.state.installed or self.state.blocked or (self.operation and not self.operation.done()):
            return
        if any(self._handlers[key].panel.running for key in AUCTION_TASKS if key in self._handlers):
            if manual:
                self.view.finish_test(task_id, '当前正在拍卖，请等待拍卖结束')
            return
        self.state.stop_operation = False
        ctx_task = copy.deepcopy(self.daily_config().tasks[task_id])
        end = None
        if ctx_task.schedule.kind == 'daily_window':
            end = datetime.combine(datetime.now(BEIJING).date(), ctx_task.schedule.end, BEIJING)
        context = TaskContext(ctx_task, end, lambda: self.state.closing or self.state.stop_operation or not self.state.installed)
        self._active_task = task_id
        self.view.set_operation_running(True)
        self.operation = asyncio.create_task(self._run(context, manual))

    async def _run(self, context, manual: bool) -> None:
        task_id = context.task.task_id
        LOG.info('任务开始：%s%s', context.task.name, '（手动测试）' if manual else '')
        message = ''
        delay = context.task.schedule.interval_seconds
        timed_out = owns_timeout_block = False
        timeout_reason = '任务超时；等待当前请求收尾后需核对'
        stop_before_timeout = False
        session = self.state.installed
        try:
            if manual and task_id in LOCAL_CHALLENGES:
                job = asyncio.create_task(run_training(context, self._arena_params()))
            else:
                job = asyncio.create_task(self._handlers[task_id].run(context, force_trigger=manual))
            done, _ = await asyncio.wait({job}, timeout=context.task.timeout_seconds)
            if not done:
                # 只请求在安全步骤停止，不取消已经发到游戏的请求/恢复。
                timed_out = True
                stop_before_timeout = self.state.stop_operation
                self.state.stop_operation = True
                if not self.state.blocked:
                    self.state.blocked = timeout_reason
                    owns_timeout_block = True
                LOG.warning('任务达到单轮时限：%s；停止追加操作，等待当前请求确认及收尾', context.task.name)
            try:
                result = await job
            except RetryableTaskError as exc:
                message = str(exc)
                delay = context.task.retry_seconds
                LOG.warning('任务暂不可执行：%s，%s；%.1f秒后再检查', context.task.name, message, delay)
                result = None
            # 仅在任务已收尾或明确未执行时交还大厅。拍卖准备会把页面留给拍卖器。
            if (not manual and task_id not in AUCTION_TASKS and not self.state.stop_operation
                    and not self.state.blocked and not self.state.closing and session
                    and self.state.installed == session and getattr(self.transport, 'connected', False)
                    and not any(self._handlers[k].panel.running for k in AUCTION_TASKS if k in self._handlers)):
                try:
                    await self.transport.call('home')
                    self.home_warning = ''
                except RetryableTaskError as exc:
                    self.home_warning = '返回大厅未确认：' + str(exc)
                    LOG.warning('%s，%s', context.task.name, self.home_warning)
            if result is None:
                return
            if (timed_out and result.safe_to_resume and owns_timeout_block
                    and self.state.blocked == timeout_reason and self.state.installed == session
                    and not self.state.closing):
                self.state.blocked = ''
                if not stop_before_timeout and self.running and not self.stopping:
                    self.state.stop_operation = False
                LOG.info('任务超时后已确认安全收尾：%s；已解除本次超时暂停', context.task.name)
            message = result.message
            if result.next_delay_seconds is not None:
                delay = result.next_delay_seconds
            if manual or result.status == 'success':
                LOG.info('任务结束：%s，%s；下次检查=%.1f秒后', context.task.name, message, delay)
            else:
                LOG.info('任务结束：%s，状态=%s，%s；下次检查=%.1f秒后',
                         context.task.name, result.status, message, delay)
            if self.state.blocked:
                raise ExecutionUncertain(self.state.blocked)
        except Exception as exc:
            self.state.blocked = str(exc)
            self.state.blocked_session = self.state.installed or self.state.blocked_session
            message = '已暂停：' + str(exc)
            self.view.set_connection(connected=self.view.game_connected, target_appid=getattr(self.transport, 'TARGET_APPID', TARGET_APPID), runtime_ready=False)
            LOG.warning('插件任务暂停：%s', exc)
            if not manual and self.running and not self.state.closing:
                notify('遗弃之地日常已暂停', str(exc))
        finally:
            if self.home_warning and not manual and not self.state.blocked and task_id not in AUCTION_TASKS:
                message = '；'.join(filter(None, (message, self.home_warning)))
            returned_home = False
            if self.state.stop_operation:
                returned_home = await self._return_home_after_stop()
            self.stopping = False
            current_task = self.daily_config().tasks.get(task_id)
            interrupted = self.state.stop_operation and not self.state.blocked
            if not (manual and (task_id in LOCAL_CHALLENGES or task_id in ("boss_daily", "pve_daily"))):
                self._task_due[task_id] = (0.0 if interrupted or current_task != context.task
                                           else time.monotonic() + delay)
            self.view.task_panels[task_id].runtime_message.setText(message or '任务已收尾')
            self._active_task = None
            self.view.set_operation_running(False)
            if manual:
                self.view.finish_test(task_id, '托管已结束，已返回游戏主界面' if returned_home else message or '测试已收尾')
            else:
                self.view.action_label.setText('托管已结束，已返回游戏主界面' if returned_home else message or '任务已收尾')

    # ── 堵门本地演练（PVE辅助页的测试按钮）──

    def begin_gate_drill(self, kind: str) -> None:
        if self.state.closing or not self.state.installed or self.state.blocked or self.busy:
            self.view.finish_gate_drill('无法演练：当前会话不允许操作或已有操作正在进行')
            return
        if any(self._handlers[key].panel.running for key in AUCTION_TASKS if key in self._handlers):
            self.view.finish_gate_drill('当前正在拍卖，请等待拍卖结束')
            return
        self.state.stop_operation = False
        self.view.set_operation_running(True)
        self.operation = asyncio.create_task(self._run_gate_drill(kind))

    async def _run_gate_drill(self, kind: str) -> None:
        LOG.info('堵门本地演练开始：%s', kind)
        message = ''
        try:
            task = GateDrillTask(ResidentGame(self.transport), self.view.store.path.parent)
            stop = lambda: self.state.closing or self.state.stop_operation or not self.state.installed
            message = await task.run(kind, stop)
            LOG.info('堵门本地演练结束：%s', message)
        except Exception as exc:
            message = '本地演练失败：' + (str(exc) or type(exc).__name__)
            LOG.warning('堵门本地演练失败：%s', exc)
        finally:
            self.view.set_operation_running(False)
            self.view.finish_gate_drill(message or '演练已收尾')

    async def wait_operation(self) -> None:
        if self.operation:
            await asyncio.shield(self.operation)
