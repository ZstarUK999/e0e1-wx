"""节点内的小项实现：每个小项读游戏状态、按需执行，返回完成/跳过/待做。"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from .energy import EnergyTask
from .routine import DONE_ITEM, SKIP_ITEM, ItemResult, pending, seconds_until
from .scheduler import BEIJING, ExecutionUncertain, RetryableTaskError, TaskResult

LOG = logging.getLogger("plugin_manager.routine")

# 特权卡里只领这四项；摸金、挂机、鬼仆没有每日领取。
PRIVILEGE_PAGES = ("life", "month", "mine", "artifact")
# 驿站一天最多刷新的轮数保护：游戏实测总数 5，这里留余量防止死循环。
MAX_STATION_ROUNDS = 12


def _param(task, key, default=None):
    value = (task.params or {}).get(key, default)
    return value


def _int_param(task, key, default=0, low=0, high=1_000_000_000):
    value = _param(task, key, default)
    if type(value) is not int or not low <= value <= high:
        raise RetryableTaskError(f"{key} 必须是 {low} 至 {high} 的整数")
    return value


def _bool_param(task, key, default=False):
    value = _param(task, key, default)
    if type(value) is not bool:
        raise RetryableTaskError(f"{key} 必须是布尔开关")
    return value


def _ids_param(task, key):
    value = _param(task, key, [])
    if not isinstance(value, list) or any(type(v) is not int or v <= 0 for v in value):
        raise RetryableTaskError(f"{key} 必须是正整数列表")
    return list(dict.fromkeys(value))


def _receipt(value, label):
    if not isinstance(value, dict):
        raise ExecutionUncertain(f"{label}结果未确认")
    return value


# ── 黄泉集市 ──

async def market_station(task, clock) -> ItemResult:
    """无常驿站：看广告类在售即买，兑换类只买勾选的；再用光刷新次数，每刷一次都再买一轮。"""
    selected = _ids_param(task, "market_items")
    reserve = _int_param(task, "gold_reserve", 8000)
    use_refresh = _bool_param(task, "market_refresh", True)
    bought_total = 0
    for _ in range(MAX_STATION_ROUNDS):
        bought = _receipt(await task.game.routine_call("market_buy", {"ids": selected, "gold_reserve": reserve}),
                          "驿站购买")
        bought_total += len(bought.get("bought") or [])
        for row in bought.get("skipped") or []:
            LOG.info("无常驿站跳过：%s（%s）", row.get("name") or row.get("id"), row.get("reason"))
        for row in bought.get("failed") or []:
            LOG.warning("无常驿站购买失败：%s（%s）", row.get("name") or row.get("id"), row.get("reason"))
        if bought.get("failed"):
            return pending(f"驿站有{len(bought['failed'])}件购买失败，稍后重试", 600)
        if not use_refresh:
            break
        receipt = _receipt(await task.game.routine_call("market_refresh", {}), "驿站刷新")
        if not receipt.get("refreshed"):
            LOG.info("无常驿站不再刷新：%s（%s/%s）", receipt.get("reason"),
                     receipt.get("refresh_used"), receipt.get("refresh_total"))
            break
    return ItemResult("done", f"驿站本次购买{bought_total}件")


async def market_lucky(task, clock) -> ItemResult:
    """路边拾遗：铜钱分区的每日看广告项。"""
    receipt = _receipt(await task.game.routine_call("market_lucky", {}), "路边拾遗")
    return ItemResult("done", "路边拾遗已领取" if receipt.get("bought") else str(receipt.get("reason") or ""))


async def market_week_free(task, clock) -> ItemResult:
    """领取各商店每日赠礼和免费礼包。"""
    receipt = _receipt(await task.game.routine_call("market_week_free", {}), "每日赠礼领取")
    claimed, failed = receipt.get("claimed") or [], receipt.get("failed") or []
    if failed:
        LOG.warning("每日赠礼领取失败：%s", failed)
        return pending(f"每日赠礼有{len(failed)}项免费领取失败，稍后重试", 900)
    return ItemResult("done", f"已领取：{'、'.join(claimed)}" if claimed else str(receipt.get("reason") or "没有可领取项"))


async def market_privilege(task, clock) -> ItemResult:
    """特权卡：月卡/终身卡、三尸、法器的每日奖励。"""
    receipt = _receipt(await task.game.routine_call("privilege_claim", {
        "pages": list(PRIVILEGE_PAGES), "claim_energy": _bool_param(task, "claim_daily_energy", True)}), "特权卡领取")
    kept = [row for row in receipt.get("skipped") or [] if row.get("energy")]
    for row in kept:
        LOG.info("特权卡未领：%s，%s", row.get("key"), row.get("reason"))
    claimed, failed = receipt.get("claimed") or [], receipt.get("failed") or []
    if failed:
        LOG.warning("特权卡领取失败：%s", failed)
        return pending(f"特权卡有{len(failed)}项领取失败，稍后重试", 900)
    note = f"；为攒体力未领{len(kept)}项：{'、'.join(str(row.get('key')) for row in kept)}" if kept else ""
    return ItemResult("done", f"已领取{len(claimed)}项：{'、'.join(claimed) or '无'}{note}")


# ── 固定玩法 ──

def _run_result(receipt, fallback):
    message = str(receipt.get("message") or fallback)
    if receipt.get("pending"):
        return pending(message, receipt.get("delay"))
    return ItemResult("done", message)


async def fixed_five_prison(task, clock) -> ItemResult:
    receipt = _receipt(await task.game.routine_call("five_prison_run", {}), "五行狱")
    return _run_result(receipt, "五行狱未完成")


class _GearSwapSweep(EnergyTask):
    """复用体力扫荡的换装/恢复：切到贪财最高的已有方案，执行一次指定操作，再恢复原配置。"""

    def __init__(self, game, op: str):
        super().__init__(game, None)
        self.op = op
        self.receipt = None

    async def perform(self, ctx, best_score: float) -> TaskResult:
        self.receipt = _receipt(await self.game.routine_call(self.op, {}), "换装后扫荡")
        return TaskResult("success", str(self.receipt.get("message") or ""))


async def fixed_black_fog(task, clock, ctx) -> ItemResult:
    state = _receipt(await task.game.routine_call("black_fog_state", {}), "黑雾之境状态")
    if state.get("never_passed"):
        return ItemResult("skip", "黑雾之境尚未通关任何关卡")
    if state.get("can_unlock"):
        return ItemResult("done", "黑雾之境有新关卡可解锁，跳过扫荡")
    if not state.get("left"):
        return ItemResult("done", "黑雾之境今日次数已用完")
    if not _bool_param(task, "black_fog_swap", True):
        return _run_result(_receipt(await task.game.routine_call("black_fog_run", {}), "黑雾之境"), "黑雾之境未完成")
    sweeper = _GearSwapSweep(task.game, "black_fog_run")
    swap_ctx = _with_params(ctx, {"formation_eye_name": _param(task, "formation_eye_name", "双子僵尸")})
    async with task.game.transaction(None):
        await task.game.home()
        result = await sweeper._sweep(swap_ctx)
    if sweeper.receipt is None:
        # 换装条件不满足（缺方案/阵眼）时没有扫荡，交给下次检查。
        return pending(f"黑雾之境未换装：{result.message}", 1800)
    return _run_result(sweeper.receipt, "黑雾之境未完成")


def _with_params(ctx, params):
    from dataclasses import replace
    task = replace(ctx.task, params={**(ctx.task.params or {}), **params})
    return replace(ctx, task=task)


async def fixed_tomb_quick(task, clock) -> ItemResult:
    # 三尸、法器各自的黄金次数；旧配置只有合并的 tomb_paid_times，用作两边的默认值。
    legacy = _int_param(task, "tomb_paid_times", 0, 0, 99)
    paid = {"sanshi": _int_param(task, "tomb_paid_sanshi", legacy, 0, 99),
            "artifact": _int_param(task, "tomb_paid_artifact", legacy, 0, 99)}
    receipt = _receipt(await task.game.routine_call("tomb_quick_run", {"paid": paid,
                                                                       "gold_reserve": _int_param(task, "gold_reserve", 8000)}),
                       "阴墟墓葬快速收获")
    return _run_result(receipt, "快速收获未完成")


# ── 阴司日常 ──

async def legion_contrib(task, clock) -> ItemResult:
    """每天记一次全员贡献。只读界面数据，失败了稍后重试，不影响其他小项。"""
    # 先回大厅：阴司界面若从昨天一直开着，数据不会刷新。
    await task.game.home()
    try:
        count = await task.contrib_recorder()
    except Exception as exc:
        raise RetryableTaskError(f"读取成员贡献失败：{exc}") from exc
    finally:
        try:
            await task.game.home()
        except RetryableTaskError as exc:
            LOG.warning("记录贡献后返回主界面未确认：%s", exc)
    return ItemResult("done", f"已记录{count}位成员的贡献") if count else pending("本阴司成员尚未同步，稍后重试", 600)


async def legion_sign(task, clock) -> ItemResult:
    receipt = _receipt(await task.game.routine_call("legion_sign", {}), "阴司签到")
    return ItemResult("done", str(receipt.get("message") or "已处理"))


async def legion_reward(task, op, label) -> ItemResult:
    receipt = _receipt(await task.game.routine_call(op, {}), label)
    message = str(receipt.get("message") or label)
    if receipt.get("done"):
        return ItemResult("done", message)
    if receipt.get("skip"):
        return ItemResult("skip", message)
    if op == "legion_salary" and receipt.get("pending"):
        return pending(message, 3600)
    raise ExecutionUncertain(f"{label}结果未确认")


async def legion_free_shop(task, clock) -> ItemResult:
    receipt = _receipt(await task.game.routine_call("legion_free_shop", {}), "阴司通宝领取")
    return ItemResult("done", str(receipt.get("message") or "已处理"))


async def legion_bargain(task, clock) -> ItemResult:
    """砍一刀：先砍一次；20:00 后人数超过 50 就买，23:00 售价为负也买。"""
    server_now = clock.get("server_now")
    if type(server_now) not in (int, float):
        raise ExecutionUncertain("服务器时间未同步")
    reserve = _int_param(task, "gold_reserve", 8000)
    state = _receipt(await task.game.routine_call("legion_bargain_state", {}), "砍一刀状态")
    if state.get("unavailable"):
        return ItemResult("skip", str(state.get("reason") or "今天换过阴司，不能操作"))
    if not state.get("ready"):
        return pending(str(state.get("reason") or "砍价数据未就绪"), 600)
    if state.get("purchased"):
        return ItemResult("done", "今日已购买")
    if not state.get("bargained"):
        receipt = _receipt(await task.game.routine_call("legion_bargain_act", {"buy": False}), "砍一刀")
        LOG.info("砍一刀：%s", receipt.get("message") or f"已砍，当前售价 {receipt.get('price')}")
        return pending("已砍一刀，等 20:00 后检查人数", seconds_until(server_now, time(20, 0)) or 60)
    count, price = state.get("join_count"), state.get("price")
    if type(count) is not int or type(price) is not int:
        raise ExecutionUncertain("砍一刀人数或售价未确认")
    after_eight = seconds_until(server_now, time(20, 0)) == 0
    after_eleven = seconds_until(server_now, time(23, 0)) == 0
    if not ((after_eight and count > 50) or (after_eleven and price < 0)):
        if not after_eight:
            return pending(f"已砍{count}人，售价{price}，等 20:00 后再检查", seconds_until(server_now, time(20, 0)))
        if not after_eleven:
            return pending(f"已砍{count}人（不足51人），等 23:00 再看售价", seconds_until(server_now, time(23, 0)) or 600)
        return pending(f"已砍{count}人，售价{price}不为负，暂不购买", 600)
    receipt = _receipt(await task.game.routine_call("legion_bargain_act",
                                                    {"buy": True, "expect_price": price, "gold_reserve": reserve}),
                       "砍一刀购买")
    return ItemResult("done", str(receipt.get("message") or f"已按{price}购买（{count}人）"))


async def legion_ghost_gate(task, clock) -> ItemResult:
    server_now = clock.get("server_now")
    receipt = _receipt(await task.game.routine_call("ghost_gate_run", {}), "鬼门关")
    if receipt.get("done"):
        return ItemResult("done", str(receipt.get("message") or ""))
    if receipt.get("skip"):
        return ItemResult("skip", str(receipt.get("message") or ""))
    delay = receipt.get("delay")
    if delay is None:
        delay = seconds_until(server_now, time(10, 0)) or 900
    return pending(str(receipt.get("message") or "鬼门关未到可执行时间"), delay)


async def daily_cross_arena(task, clock) -> ItemResult:
    """巅峰斗法：报名/预报名；正赛期间在「当天 24:00 与结算开始中较早者」前 N 分钟挑战。"""
    server_now = clock.get("server_now")
    if type(server_now) not in (int, float):
        raise ExecutionUncertain("服务器时间未同步")
    info = _receipt(await task.game.routine_call("cross_arena_members", {"status_only": True}), "巅峰斗法信息")
    stage = info.get("stage")
    if type(stage) is not int:
        raise ExecutionUncertain("巅峰斗法阶段未确认")
    if info.get("can_sign_up"):
        signed = _receipt(await task.game.routine_call("cross_arena_sign_up", {}), "巅峰斗法报名")
        LOG.info("巅峰斗法报名：本轮%s，下一轮%s", "已报名" if signed.get("signed_up") else "未报名",
                 "已预报名" if signed.get("pre_signed_up") else "未预报名")
    if stage != 3 or not info.get("signed_up"):
        # 不在正赛或本轮没报上：报名处理完就算今天完成，明天再看。
        return ItemResult("done", f"巅峰斗法阶段{stage}，{'已报名' if info.get('signed_up') else '本轮未报名'}")
    stage_at = info.get("stage_at") or {}
    lead = _int_param(task, "cross_arena_lead_minutes", 5, 1, 120) * 60
    settlement = stage_at.get("4") or stage_at.get(4)
    now = float(server_now)
    local = datetime.fromtimestamp(now, BEIJING)
    deadline = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), BEIJING).timestamp()
    if isinstance(settlement, (int, float)) and settlement > 0:
        deadline = min(deadline, float(settlement))
    if now < deadline - lead:
        wait = deadline - now - lead
        return pending(f"巅峰斗法 {int(wait // 60)} 分钟后再挑战", max(60.0, wait))
    if now >= deadline:
        return ItemResult("done", "已过今天的挑战时间")
    receipt = _receipt(await task.game.routine_call("cross_arena_run", _arena_args(task)), "巅峰斗法挑战")
    LOG.info("巅峰斗法：挑战 %s，买券 %s 张", receipt.get("challenged"), receipt.get("bought"))
    return ItemResult("done", str(receipt.get("message") or "巅峰斗法已执行"))


def _arena_args(task) -> dict:
    from .routine import HIDDEN_PLAYER_IDS
    excluded = [i for i in _ids_param(task, "cross_arena_excluded_ids")] + sorted(HIDDEN_PLAYER_IDS)
    return {"excluded_ids": list(dict.fromkeys(excluded)),
            "skip_same_legion": _bool_param(task, "skip_same_legion", False),
            "buy_tickets": _int_param(task, "cross_arena_buy_tickets", 0, 0, 999),
            "gold_reserve": _int_param(task, "gold_reserve", 8000)}


def item_runners(task, progress, ctx=None):
    """按节点给出小项；对时间不敏感的先做，等时间点的放后面。"""
    if task.node == "market":
        # 攒体力时用单独的完成记录：当天重新打开开关，仍会去领还没领的体力。
        privilege = "market_privilege" if _bool_param(task, "claim_daily_energy", True) else "market_privilege_no_energy"
        return [("market_station", lambda clock: market_station(task, clock)),
                ("market_lucky", lambda clock: market_lucky(task, clock)),
                ("market_week_free", lambda clock: market_week_free(task, clock)),
                (privilege, lambda clock: market_privilege(task, clock))]
    if task.node == "fixed":
        return [("five_prison", lambda clock: fixed_five_prison(task, clock)),
                ("black_fog", lambda clock: fixed_black_fog(task, clock, ctx)),
                ("tomb_quick", lambda clock: fixed_tomb_quick(task, clock))]
    if task.node == "legion":
        return [*([("contrib", lambda clock: legion_contrib(task, clock))] if getattr(task, "contrib_recorder", None) else []),
                ("sign", lambda clock: legion_sign(task, clock)),
                ("salary", lambda clock: legion_reward(task, "legion_salary", "阴司俸禄")),
                *([] if task.params.get("full_shipping") else [("shipping", lambda clock: legion_reward(task, "legion_shipping", "黄泉货舫"))]),
                ("free_shop", lambda clock: legion_free_shop(task, clock)),
                ("bargain", lambda clock: legion_bargain(task, clock)),
                ("ghost_gate", lambda clock: legion_ghost_gate(task, clock)),
                ("cross_arena", lambda clock: daily_cross_arena(task, clock))]
    raise ValueError(f"未知日常节点：{task.node}")
