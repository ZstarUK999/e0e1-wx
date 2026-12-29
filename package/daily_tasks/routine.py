"""日常扩展节点：黄泉集市、固定玩法、阴司日常。

每个节点由若干小项组成，小项自己回答三件事：done（当天做完/已无可做）、
skip（当天条件不满足，跳过）、pending（还没到时间或还要再来）。
完成情况按「角色ID + 游戏日」缓存到本地，当天再执行时直接跳过已完成的小项；
真正的执行仍以游戏实时数据为准，缓存只省一次检查。
"""

from __future__ import annotations

import logging
from datetime import datetime, time

from .progress import DONE, SKIP, DailyProgress, _today
from .scheduler import BEIJING, ExecutionUncertain, RetryableTaskError, TaskContext, TaskResult

LOG = logging.getLogger("plugin_manager.routine")

NODE_NAMES = {"market": "黄泉集市", "fixed": "固定玩法", "legion": "阴司日常"}
# v3 补查三尸免费之礼，保留俸禄和鬼门关已有的完成记录。
ITEM_CACHE_SUFFIX = {"market_week_free": "_v3", "salary": "_v2", "ghost_gate": "_v2"}
# 本软件所有用户都不挑战的玩家，界面上不显示、也不允许被勾掉。
HIDDEN_PLAYER_IDS = frozenset({12402987})
# 没到时间点/没有可做事项时的复查间隔；时间点由各小项自己给出更精确的等待。
IDLE_SECONDS = 1800.0
# 单个小项未获准（导航失败等，明确没有执行）时的复查间隔；不影响同节点其他小项。
ITEM_RETRY_SECONDS = 600.0


class ItemResult:
    __slots__ = ("state", "message", "delay")

    def __init__(self, state: str, message: str = "", delay: float | None = None):
        if state not in (DONE, SKIP, "pending"):
            raise ValueError(f"未知小项状态：{state}")
        self.state, self.message, self.delay = state, message, delay


DONE_ITEM = ItemResult(DONE)
SKIP_ITEM = ItemResult(SKIP)


def pending(message: str, delay: float | None = None) -> ItemResult:
    return ItemResult("pending", message, delay)


def _beijing(server_now: float) -> datetime:
    return datetime.fromtimestamp(float(server_now), BEIJING)


def seconds_until(server_now: float, at: time) -> float:
    """距离下一个北京时间 at 还有多少秒；已过点返回 0。"""
    now = _beijing(server_now)
    target = datetime.combine(now.date(), at, BEIJING)
    return max(0.0, (target - now).total_seconds())


class RoutineTask:
    """按节点顺序执行小项；节点内全部完成或跳过后，节点标记为全部完成。"""

    def __init__(self, game, node: str, progress_path, params=None, extra_params=None, contrib_recorder=None):
        if node not in NODE_NAMES:
            raise ValueError(f"未知日常节点：{node}")
        self.game, self.node, self.progress_path = game, node, progress_path
        self.params = params or {}
        # 别的任务面板里保存的参数（巅峰斗法设置在「定时斗法」面板），执行时现取。
        self.extra_params = extra_params
        # 打开本阴司并把成员贡献记到本地，返回记到的人数；没有阴司透视页面时为 None。
        self.contrib_recorder = contrib_recorder

    def _items(self, progress: DailyProgress, ctx: TaskContext) -> list[tuple[str, callable]]:
        from .routine_items import item_runners
        return item_runners(self, progress, ctx)

    async def run(self, ctx: TaskContext, *, force_trigger: bool = False) -> TaskResult:
        clock = await self.game.routine_clock()
        if not isinstance(clock, dict) or not isinstance(clock.get("role_id"), int):
            raise ExecutionUncertain("无法确认当前角色，节点未执行")
        day = _today(clock.get("server_now"))
        params = dict(self.extra_params() if callable(self.extra_params) else {})
        params.update(ctx.task.params or {})
        self.params = params
        progress = DailyProgress(self.progress_path, clock["role_id"], day)
        name = NODE_NAMES[self.node]
        remaining = []
        next_delay = float("inf")
        done_count = skipped_count = 0
        for item_id, runner in self._items(progress, ctx):
            cache_key = item_id + ITEM_CACHE_SUFFIX.get(item_id, "")
            cached = progress.get(self.node, cache_key)
            # 手动测试不看缓存：小项自己会按游戏实时数据判断，已做完的不会重复花费。
            if cached in (DONE, SKIP) and not force_trigger:
                continue
            if item_id == "salary" and not force_trigger:
                wait = progress.salary_check_at - float(clock.get("server_now") or 0)
                if 0 < wait <= 3600:
                    remaining.append(item_id)
                    next_delay = min(next_delay, wait)
                    continue
            if ctx.stop_requested():
                return TaskResult("waiting", f"{name}：已请求停止，剩余小项留到下次")
            try:
                result = await runner(clock)
            except RetryableTaskError as exc:
                # 明确未执行（导航失败、条件不满足）：记下原因，继续同节点的其他小项。
                LOG.warning("%s：小项未执行 %s，%s", name, item_id, exc)
                remaining.append(item_id)
                next_delay = min(next_delay, ITEM_RETRY_SECONDS)
                continue
            if result.state in (DONE, SKIP):
                progress.mark(self.node, cache_key, result.state)
                if result.state == DONE:
                    done_count += 1
                    LOG.info("%s：小项完成 %s%s", name, item_id, f"（{result.message}）" if result.message else "")
                else:
                    skipped_count += 1
                    LOG.info("%s：小项跳过 %s，%s", name, item_id, result.message or "当天条件不满足")
                continue
            remaining.append(item_id)
            delay = IDLE_SECONDS if result.delay is None else max(1.0, result.delay)
            if item_id == "salary":
                progress.defer_salary(float(clock["server_now"]) + delay)
            else:
                delay = min(delay, IDLE_SECONDS)
            next_delay = min(next_delay, delay)
            if result.message:
                LOG.info("%s：小项待做 %s，%s", name, item_id, result.message)
            # 时间点小项不阻断同节点里其他小项：比如砍一刀要等到 20:00，
            # 但报名、签到这类不依赖时间的小项仍要当天先做完。
            continue
        if not remaining:
            return TaskResult("success", f"{name}：当天全部完成（完成{done_count}项，跳过{skipped_count}项）")
        return TaskResult("waiting", f"{name}：已完成{done_count}项，跳过{skipped_count}项，"
                                      f"剩余{len(remaining)}项：{'、'.join(remaining)}", next_delay)
