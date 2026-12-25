"""堵门玩法日常：鬼门关开战、诡道深渊、钟馗伏魔普通版（25 关）。

战斗里的出牌交给「PVE辅助 → 自动堵门」；这里只决定什么时候进场、打哪一关、何时领奖。
每次调度最多开一局，打完把调度权交回，下一轮再看还要不要打。

- 鬼门关：开战当天（北京时间 0 点到 20 点）用最高难度打一次；当天已打过（含手动）就不再打。
  20 点战斗结束进入领奖阶段后，领阴司奖励和排名奖励。
- 诡道深渊：先把所有能打的关卡打到 1 星，再 2 星、3 星，直到挑战券用完；输了当天就停。
  能打的都打完、券还有剩时停下，剩券留着。
- 钟馗伏魔：每期（3 天）打一次普通版，三条词条树拉到当前能选的最高级，不管输赢；打完领积分奖励。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

from .progress import _today
from .scheduler import BEIJING, ExecutionUncertain, TaskResult

LOG = logging.getLogger("plugin_manager.pve_daily")
KINDS = {"legion": "鬼门关", "abyss": "诡道深渊", "zhongkui": "钟馗伏魔"}
# 单局最长等待：钟馗 25 波最久，留足余量。
BATTLE_SECONDS = 900
IDLE_SECONDS = 1800.0
LONG_IDLE = 3 * 3600.0


def _until(server_now: float, target: float | None, fallback: float = IDLE_SECONDS) -> float:
    if not target:
        return fallback
    return max(60.0, float(target) - float(server_now) + 30.0)


def _next_day(server_now: float) -> float:
    now = datetime.fromtimestamp(float(server_now), BEIJING)
    tomorrow = datetime.combine((now + timedelta(days=1)).date(), datetime.min.time(), BEIJING)
    return tomorrow.timestamp() + 300


class PveDailyTask:
    def __init__(self, game, directory):
        self.game = game
        self.directory = Path(directory)

    # ── 本地记录：只省掉不必要的导航，真正能不能打仍以游戏实时数据为准 ──
    def _load(self, role) -> dict:
        try:
            return json.loads((self.directory / f"{role}.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            return {}

    def _save(self, role, data: dict) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / f"{role}.json"
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            temp.replace(path)
        except OSError as exc:
            LOG.warning("堵门日常记录写入失败：%s", exc)

    def _log_path(self, role, kind) -> Path:
        return self.directory.parent / "gate-logs" / f"daily-{kind}-{role}-{time.time_ns()}.jsonl"

    async def _battle(self, ctx, role, kind, args) -> dict:
        """进场并等到结算返回大厅；中途停止或超时按结果未知处理。"""
        call = self.game.transport.call
        path = self._log_path(role, kind)

        def write(event, **data):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf8") as stream:
                    stream.write(json.dumps(dict(event=event, timestamp=time.time(), **data), ensure_ascii=False,
                                            separators=(",", ":"), default=str) + "\n")
            except (OSError, ValueError, TypeError):
                pass

        name = KINDS[kind]
        result = await call("routine_pve_start", {"kind": kind, "role": str(role), **args})
        write("start", **result)
        if result.get("state") != "running":
            return result
        LOG.info("堵门日常：%s 已点击挑战，对局日志 %s", name, path)
        deadline = time.monotonic() + BATTLE_SECONDS
        next_log = 0.0
        try:
            while True:
                if ctx.stop_requested() or time.monotonic() >= deadline:
                    await call("routine_pve_stop", {"kind": kind})
                    raise ExecutionUncertain(f"{name}已停止自动等待，请手动完成本局")
                await asyncio.sleep(2)
                result = await call("routine_pve_poll", {"kind": kind})
                if result.get("state") != "running":
                    write("end", **result)
                    break
                if result.get("time", 0) >= next_log:
                    next_log = result.get("time", 0) + 30
                    write("poll", **result)
        except ExecutionUncertain:
            raise
        except Exception as exc:
            raise ExecutionUncertain(f"{name}：{exc}") from exc
        if result.get("state") != "done":
            raise ExecutionUncertain(f"{name}：{result.get('message') or '没有结算回执'}")
        return result

    # ── 各玩法：返回 (本轮是否开了一局, 说明, 下次检查前的等待秒数) ──
    async def _legion(self, ctx, role, record):
        call = self.game.transport.call
        state = await call("routine_pve_state", {"kind": "legion"})
        now = float(state.get("server_now") or time.time())
        phase, war = state.get("phase"), str(state.get("war_id") or "")
        mine = record.setdefault("legion", {})
        if mine.get("war") != war:
            mine.clear()
            mine["war"] = war
        if state.get("bye"):
            return False, "本轮轮空", LONG_IDLE
        if phase == "prepare":
            return False, "备战中，开战后再打", _until(now, state.get("battle_start"))
        if phase == "start":
            if state.get("fought") or mine.get("fought"):
                mine["fought"] = True
                return False, "今天已打过，20:00 后领奖", _until(now, state.get("battle_end"))
            if not state.get("gate"):
                return False, "未开启「PVE辅助 → 自动堵门」，不进场", IDLE_SECONDS
            result = await self._battle(ctx, role, "legion", {})
            if result.get("state") == "done":
                mine["fought"] = True
                return True, result.get("message") or "已结算", 2
            return False, result.get("message") or "未进场", IDLE_SECONDS
        if phase == "reward":
            if mine.get("rewarded") and not (state.get("result_claim") or state.get("rank_claim")):
                return False, "奖励已领", LONG_IDLE
            if state.get("result_claim") or state.get("rank_claim"):
                result = await call("routine_pve_reward", {"kind": "legion"})
                mine["rewarded"] = True
                return False, result.get("message") or "已领奖", LONG_IDLE
            mine["rewarded"] = True
            return False, "没有可领的奖励", LONG_IDLE
        return False, "未开放", LONG_IDLE

    async def _abyss(self, ctx, role, record, day):
        call = self.game.transport.call
        mine = record.setdefault("abyss", {})
        if mine.get("day") != day:
            mine.clear()
            mine["day"] = day
        state = await call("routine_pve_state", {"kind": "abyss"})
        now = float(state.get("server_now") or time.time())
        tomorrow = _until(now, _next_day(now))
        if not state.get("open"):
            return False, "未开放", tomorrow
        target = state.get("target")
        finished = (mine.get("stopped") or ("挑战券已用完" if state.get("ticket", 0) < 1 else None)
                    or (None if target else f"能打的关卡都已通关，剩 {state.get('ticket')} 张券留着"))
        if finished:
            return False, finished + await self._abyss_sweep(ctx, mine, state), tomorrow
        if not state.get("gate"):
            return False, "未开启「PVE辅助 → 自动堵门」，不进场", IDLE_SECONDS
        result = await self._battle(ctx, role, "abyss", {"stage": target.get("stage")})
        if result.get("state") != "done":
            return False, result.get("message") or "未进场", IDLE_SECONDS
        if result.get("win") is False:
            mine["stopped"] = (result.get("message") or "挑战失败") + "，今天停止"
        return True, result.get("message") or "已结算", 2

    async def _abyss_sweep(self, ctx, mine, state) -> str:
        """挑战打完后扫荡一轮：免费次数用完，再按设置做金币扫荡。每天只做一轮。"""
        if mine.get("swept"):
            return "；" + mine["swept"]
        sweep = state.get("sweep") or {}
        paid = int(ctx.task.params.get("abyss_paid_sweeps", 0) or 0)
        reserve = int(ctx.task.params.get("gold_reserve", 8000))
        bought = int(sweep.get("bought") or 0)
        costs = list(sweep.get("costs") or [])
        wants_paid = paid > 0 and bought < len(costs) and state.get("gold", 0) - costs[bought] >= reserve
        if not sweep.get("available") or (not sweep.get("free") and not wants_paid):
            mine["swept"] = "无需扫荡（免费次数已用完" + ("" if paid else "，不做金币扫荡") + "）"
            return "；" + mine["swept"]
        result = await self.game.transport.call("routine_pve_reward",
                                                {"kind": "abyss", "paid": paid, "gold_reserve": reserve})
        mine["swept"] = result.get("message") or "已扫荡"
        return "；" + mine["swept"]

    async def _zhongkui(self, ctx, role, record):
        call = self.game.transport.call
        state = await call("routine_pve_state", {"kind": "zhongkui"})
        now = float(state.get("server_now") or time.time())
        if not state.get("open") or state.get("state") != 2:
            return False, "不在挑战期", LONG_IDLE
        mine = record.setdefault("zhongkui", {})
        if mine.get("cycle") != state.get("cycle"):
            mine.clear()
            mine["cycle"] = state.get("cycle")
        until_end = _until(now, state.get("end"), LONG_IDLE)
        if mine.get("fought") or state.get("point", 0) > 0 or state.get("boss") or state.get("can_open_boss"):
            mine["fought"] = True
            if state.get("claimable"):
                result = await call("routine_pve_reward", {"kind": "zhongkui"})
                return False, result.get("message") or "已领积分奖励", until_end
            return False, "本期已打过", until_end
        if not state.get("gate"):
            return False, "未开启「PVE辅助 → 自动堵门」，不进场", IDLE_SECONDS
        result = await self._battle(ctx, role, "zhongkui", {"cycle": state.get("cycle")})
        if result.get("state") != "done":
            return False, result.get("message") or "未进场", IDLE_SECONDS
        mine["fought"] = True
        return True, result.get("message") or "已结算", 2

    async def _preview(self) -> TaskResult:
        """测试按钮：只读三个玩法的状态，说明这一轮会做什么。"""
        call = self.game.transport.call
        legion = await call("routine_pve_state", {"kind": "legion"})
        abyss = await call("routine_pve_state", {"kind": "abyss"})
        zhongkui = await call("routine_pve_state", {"kind": "zhongkui"})
        stamp = lambda t: datetime.fromtimestamp(float(t), BEIJING).strftime("%m-%d %H:%M") if t else "未知"
        phase = {"prepare": "备战", "start": "开战", "reward": "领奖", "end": "已结束", "none": "未开放"}
        notes = ["自动堵门：" + ("已开启" if legion.get("gate") else "未开启（不会进场）")]
        notes.append(f"鬼门关：{phase.get(legion.get('phase'), legion.get('phase'))}阶段，开战 {stamp(legion.get('battle_start'))}～"
                     f"{stamp(legion.get('battle_end'))}，今天已打 {legion.get('fought', 0)} 次"
                     + ("，有奖励可领" if legion.get("result_claim") or legion.get("rank_claim") else ""))
        target = abyss.get("target")
        notes.append("诡道深渊：" + (f"券 {abyss.get('ticket')} 张，星数 {abyss.get('stars')}/{abyss.get('total')}，"
                                     + (f"下一关 {target['stage']}（{target['star']}星）" if target else "没有可打的关")
                                     if abyss.get("open") else "未开放"))
        notes.append("钟馗伏魔：" + (f"本期积分 {zhongkui.get('point')}，{stamp(zhongkui.get('end'))} 结束"
                                     + ("，有积分奖励可领" if zhongkui.get("claimable") else "")
                                     if zhongkui.get("open") and zhongkui.get("state") == 2 else "不在挑战期"))
        return TaskResult("success", "；".join(notes))

    async def run(self, ctx, *, force_trigger=False):
        if force_trigger:
            return await self._preview()
        clock = await self.game.routine_clock()
        role, now = clock.get("role_id"), clock.get("server_now")
        if not isinstance(role, int) or role <= 0 or not now:
            raise ExecutionUncertain("无法确认堵门日常角色和日期")
        day = _today(now)
        record = self._load(role)
        notes, delays = [], []
        played = False
        try:
            for kind, name in KINDS.items():
                if not ctx.task.params.get(kind, True) or ctx.stop_requested():
                    continue
                if kind == "legion":
                    played, note, delay = await self._legion(ctx, role, record)
                elif kind == "abyss":
                    played, note, delay = await self._abyss(ctx, role, record, day)
                else:
                    played, note, delay = await self._zhongkui(ctx, role, record)
                notes.append(f"{name}：{note}")
                delays.append(delay)
                LOG.info("堵门日常 %s：%s", name, note)
                if played:
                    # 每轮只占用一场；下一轮再决定还要不要打。
                    break
        finally:
            self._save(role, record)
        if not notes:
            return TaskResult("skipped", "未选择玩法或已停止")
        delay = 2 if played else max(60.0, min(delays))
        return TaskResult("success", "；".join(notes), delay, safe_to_resume=played)
