"""日常扩展节点测试：每日缓存 + 小项跳过 + 时间点等待。不连接游戏。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime

from package.daily_tasks import routine as R
from package.daily_tasks.config import load_config
from package.daily_tasks.progress import DONE, SKIP, DailyProgress
from package.daily_tasks.scheduler import BEIJING, TaskContext


def context(task_id="routine_market", params=None):
    """用 GUI 默认配置构造任务上下文，不依赖仓库里的现成 daily_tasks.json。"""
    import copy
    from package.daily_tasks.config import parse_config
    from package.plugin_manager.store import default_config
    raw = copy.deepcopy(default_config()["daily"])
    task = parse_config(raw).tasks[task_id]
    if params is not None:
        object.__setattr__(task, "params", {**task.params, **params})
    return TaskContext(task, None, lambda: False)


def day_noon():
    """北京时间某天中午对应的服务器秒。"""
    return datetime(2026, 12, 14, 12, 0, tzinfo=BEIJING).timestamp()


class FakeGame:
    def __init__(self, responses=None, now=None):
        self.responses = {"legion_salary": {"done": True}, "legion_shipping": {"done": True}, **(responses or {})}
        self.now = now if now is not None else day_noon()
        self.calls = []

    async def routine_clock(self):
        return {"role_id": 4242, "server_now": self.now, "cross_day_at": 0.0, "gold": 20000, "level": 10}

    async def routine_call(self, op, payload=None):
        self.calls.append((op, payload or {}))
        value = self.responses.get(op)
        if callable(value):
            return value(payload or {})
        return value if value is not None else {}


def test_progress_skips_items_and_resets_on_new_day(tmp_path):
    path = tmp_path / "daily-progress.json"
    first = DailyProgress(path, 4242, "2026-12-14")
    first.mark("market", "market_station", DONE)
    second = DailyProgress(path, 4242, "2026-12-14")
    assert second.get("market", "market_station") == DONE
    # 跨天整体失效
    third = DailyProgress(path, 4242, "2026-12-15")
    assert third.get("market", "market_station") == ""
    # 换角色同样失效
    other = DailyProgress(path, 9999, "2026-12-14")
    assert other.get("market", "market_station") == ""


def test_progress_ignores_broken_file(tmp_path):
    path = tmp_path / "daily-progress.json"
    path.write_text("{not json", encoding="utf-8")
    progress = DailyProgress(path, 4242, "2026-12-14")
    assert progress.get("market", "x") == ""


def test_market_node_skips_finished_items_within_one_run(tmp_path):
    async def run():
        game = FakeGame({
            "market_state": {"refresh_used": 0, "refresh_total": 0, "stock": [], "pool": []},
            "market_buy": {"bought": [{"id": 13}], "skipped": [], "failed": [], "gold": 19000},
            "market_lucky": {"bought": True}, "market_week_free": {"claimed": ["每日赠礼"]},
            "privilege_claim": {"claimed": ["month"], "skipped": [], "failed": []},
        })
        task = R.RoutineTask(game, "market", tmp_path / "p.json", {"market_items": [13], "market_refresh": False})
        result = await task.run(context("routine_market", {"market_items": [13], "market_refresh": False}))
        assert result.status == "success", result.message
        assert "完成4项" in result.message
        ops = [op for op, _ in game.calls]
        assert ops == ["market_buy", "market_lucky", "market_week_free", "privilege_claim"]
        # 第二次执行：全部命中缓存，不再调用游戏。
        again = await task.run(context("routine_market", {"market_items": [13], "market_refresh": False}))
        assert again.status == "success"
        assert len([op for op, _ in game.calls]) == 4
    asyncio.run(run())


def test_legion_bargain_waits_for_2000_then_buys_over_50(tmp_path):
    async def run():
        state = {"ready": True, "bargained": True, "purchased": False, "join_count": 51, "price": 30}
        game = FakeGame({
            "legion_sign": {"done": True},
            "legion_free_shop": {"done": True},
            "legion_bargain_state": state,
            "legion_bargain_act": {"done": True, "kind": "buy", "price": 30},
            "ghost_gate_run": {"skip": True},
        })
        # 早上：只砍不买
        game.now = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING).timestamp()
        game.responses["cross_arena_members"] = {"stage": 4, "stage_at": {}, "members": []}
        before = dict(state, bargained=False)
        game.responses["legion_bargain_state"] = before
        game.responses["legion_bargain_act"] = {"done": True, "kind": "bargain", "price": 60, "join_count": 1}
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        result = await task.run(context("routine_legion"))
        assert result.status == "waiting"
        assert any(op == "legion_bargain_act" and payload.get("buy") is False for op, payload in game.calls)
        # 20:00 后、人数超过 50：购买
        game.calls.clear()
        game.now = datetime(2026, 12, 14, 20, 5, tzinfo=BEIJING).timestamp()
        game.responses["legion_bargain_state"] = state
        game.responses["cross_arena_members"] = {"stage": 4, "stage_at": {}, "members": []}
        task2 = R.RoutineTask(game, "legion", tmp_path / "p2.json")
        result = await task2.run(context("routine_legion"))
        assert any(op == "legion_bargain_act" and payload.get("buy") is True for op, payload in game.calls)
        assert result.status == "success"
    asyncio.run(run())


def test_legion_bargain_does_not_buy_when_people_are_not_enough(tmp_path):
    async def run():
        game = FakeGame({
            "legion_sign": {"done": True},
            "legion_free_shop": {"done": True},
            "legion_bargain_state": {"ready": True, "bargained": True, "purchased": False, "join_count": 50, "price": 40},
            "ghost_gate_run": {"skip": True},
        })
        game.now = datetime(2026, 12, 14, 22, 0, tzinfo=BEIJING).timestamp()
        game.responses["cross_arena_members"] = {"stage": 4, "stage_at": {}, "members": []}
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        result = await task.run(context("routine_legion"))
        assert not any(op == "legion_bargain_act" for op, _ in game.calls)
        assert not any(op == "cross_arena_run" for op, _ in game.calls)
    asyncio.run(run())


def test_legion_bargain_buys_negative_price_after_2300(tmp_path):
    async def run():
        game = FakeGame({
            "legion_sign": {"done": True},
            "legion_free_shop": {"done": True},
            "legion_bargain_state": {"ready": True, "bargained": True, "purchased": False, "join_count": 10, "price": -5},
            "legion_bargain_act": {"done": True, "kind": "buy", "price": -5},
            "ghost_gate_run": {"skip": True},
        })
        game.now = datetime(2026, 12, 14, 23, 1, tzinfo=BEIJING).timestamp()
        game.responses["cross_arena_members"] = {"stage": 4, "stage_at": {}, "members": []}
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        result = await task.run(context("routine_legion"))
        assert any(op == "legion_bargain_act" and payload.get("buy") is True for op, payload in game.calls)
        assert result.status == "success"
    asyncio.run(run())


def test_cross_arena_waits_until_last_minutes_of_the_day(tmp_path):
    async def run():
        # 正赛第 1 天 14:20 开始，当天 24:00 前 5 分钟才出手。
        stage_at = {"3": datetime(2026, 12, 14, 14, 20, tzinfo=BEIJING).timestamp(),
                    "4": datetime(2026, 12, 16, 22, 0, tzinfo=BEIJING).timestamp()}
        game = FakeGame({"cross_arena_members": {"stage": 3, "signed_up": True, "stage_at": stage_at, "members": []}})
        game.now = datetime(2026, 12, 14, 20, 0, tzinfo=BEIJING).timestamp()
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        result = await task.run(context("routine_legion"))
        # 节点用最短等待（砍一刀 20:00 的到点检查）；巅峰斗法本身不在这里触发。
        assert result.status == "waiting"
        assert not any(op == "cross_arena_run" for op, _ in game.calls)
        assert 0 < result.next_delay_seconds <= 5 * 60 * 60 + 1
        assert not any(op == "cross_arena_run" for op, _ in game.calls)
    asyncio.run(run())


def test_cross_arena_uses_settlement_deadline_on_last_day(tmp_path):
    async def run():
        # 第 3 天结算 22:00，出手时间是 21:55，不是 23:55。
        stage_at = {"3": datetime(2026, 12, 14, 14, 20, tzinfo=BEIJING).timestamp(),
                    "4": datetime(2026, 12, 16, 22, 0, tzinfo=BEIJING).timestamp()}
        game = FakeGame({"cross_arena_members": {"stage": 3, "signed_up": True, "stage_at": stage_at, "members": []},
                         "cross_arena_run": {"done": True, "message": "挑战1次", "challenged": [1], "bought": 0}})
        game.now = datetime(2026, 12, 16, 21, 40, tzinfo=BEIJING).timestamp()
        game.responses["legion_bargain_state"] = {"ready": True, "purchased": True, "bargained": True, "join_count": 0, "price": 0}
        game.responses["ghost_gate_run"] = {"skip": True}
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        result = await task.run(context("routine_legion"))
        assert result.status == "waiting"
        assert result.next_delay_seconds == 15 * 60
        game.now = datetime(2026, 12, 16, 21, 56, tzinfo=BEIJING).timestamp()
        task2 = R.RoutineTask(game, "legion", tmp_path / "p2.json")
        result2 = await task2.run(context("routine_legion"))
        assert any(op == "cross_arena_run" for op, _ in game.calls)
        assert result2.status == "success"
    asyncio.run(run())


def test_cross_arena_only_signs_up_before_grouping(tmp_path):
    async def run():
        game = FakeGame({"cross_arena_members": {"stage": 1, "can_sign_up": True, "stage_at": {}, "members": []},
                         "cross_arena_sign_up": {"signed_up": True, "pre_signed_up": False, "changed": True}})
        task = R.RoutineTask(game, "legion", tmp_path / "p.json")
        await task.run(context("routine_legion"))
        assert any(op == "cross_arena_sign_up" for op, _ in game.calls)
        assert not any(op == "cross_arena_run" for op, _ in game.calls)
    asyncio.run(run())


def test_hidden_player_is_always_excluded(tmp_path):
    from package.daily_tasks.routine_items import _arena_args
    task = R.RoutineTask(FakeGame(), "legion", tmp_path / "p.json",
                         {"cross_arena_excluded_ids": [456]})
    args = _arena_args(task)
    assert 12402987 in args["excluded_ids"]
    assert 456 in args["excluded_ids"]


def test_bargain_never_acts_again_once_bargained(tmp_path):
    """已砍过时游戏的同一个按钮就是购买：白天绝不能再调用 act。"""
    async def run():
        game = FakeGame({
            "legion_sign": {"done": True}, "legion_free_shop": {"done": True}, "ghost_gate_run": {"skip": True},
            "legion_bargain_state": {"ready": True, "bargained": True, "purchased": False, "join_count": 60, "price": 300},
            "cross_arena_members": {"stage": 4, "stage_at": {}, "members": []},
        })
        game.now = datetime(2026, 12, 14, 15, 0, tzinfo=BEIJING).timestamp()
        await R.RoutineTask(game, "legion", tmp_path / "p.json").run(context("routine_legion"))
        assert not any(op == "legion_bargain_act" for op, _ in game.calls)
    asyncio.run(run())


def test_one_failed_item_does_not_stop_the_node(tmp_path):
    from package.daily_tasks.scheduler import RetryableTaskError

    def refuse(_):
        raise RetryableTaskError("页面未打开")

    async def run():
        game = FakeGame({"market_buy": refuse, "market_lucky": {"bought": True}, "market_week_free": {"claimed": ["每日赠礼"]},
                         "privilege_claim": {"claimed": [], "failed": []}})
        result = await R.RoutineTask(game, "market", tmp_path / "p.json").run(context("routine_market"))
        assert result.status == "waiting" and "market_station" in result.message
        assert [op for op, _ in game.calls] == ["market_buy", "market_lucky", "market_week_free", "privilege_claim"]
    asyncio.run(run())


def test_manual_test_ignores_daily_cache(tmp_path):
    async def run():
        game = FakeGame({"market_buy": {"bought": []}, "market_refresh": {"refreshed": False},
                         "market_lucky": {"bought": True}, "market_week_free": {"claimed": ["每日赠礼"]}, "privilege_claim": {"claimed": []}})
        task = R.RoutineTask(game, "market", tmp_path / "p.json")
        await task.run(context("routine_market"))
        count = len(game.calls)
        await task.run(context("routine_market"))
        assert len(game.calls) == count
        await task.run(context("routine_market"), force_trigger=True)
        assert len(game.calls) == count * 2
    asyncio.run(run())


def test_black_fog_reuses_energy_gear_swap_and_restores(tmp_path):
    """黑雾之境复用体力扫荡的换装：选阵眼 → 换贪财最高方案 → 扫荡 → 恢复原配置。"""
    from contextlib import asynccontextmanager
    original = {"selection": {"eye": 7, "sanshi": 1, "artifact": 2, "plan": 0}, "formation": 1}

    class SwapGame(FakeGame):
        @asynccontextmanager
        async def transaction(self, journal):
            yield

        async def home(self): self.calls.append(("home", {}))
        async def catalog(self, name):
            self.calls.append(("catalog", {"name": name}))
            return {"eye": 9, "sanshi": [1, 3], "magic": [{"artifact": 2, "plan": 0}]}
        async def capture(self): self.calls.append(("capture", {})); return original
        async def set_eye(self, eye): self.calls.append(("eye", {"eye": eye}))
        async def optimize(self):
            self.calls.append(("optimize", {}))
            return {"choice": {"sanshi": 3, "artifact": 2, "plan": 0}, "gold": 120}
        async def restore(self, value): self.calls.append(("restore", {})); return value

    async def run():
        game = SwapGame({"five_prison_run": {"done": True},
                         "black_fog_state": {"left": 2, "can_unlock": False, "never_passed": False},
                         "black_fog_run": {"done": True, "message": "黑雾之境扫荡2次"},
                         "tomb_quick_run": {"done": True}})
        result = await R.RoutineTask(game, "fixed", tmp_path / "p.json").run(context("routine_fixed"))
        ops = [op for op, _ in game.calls]
        start = ops.index("catalog")
        assert ops[start:start + 7] == ["catalog", "capture", "eye", "optimize", "black_fog_run", "restore", "home"]
        assert result.status == "success", result.message
    asyncio.run(run())


def test_tomb_quick_paid_times_are_per_tomb_type(tmp_path):
    async def run():
        game = FakeGame({"five_prison_run": {"done": True}, "black_fog_state": {"left": 0},
                         "tomb_quick_run": {"done": True}})
        params = {"tomb_paid_sanshi": 2, "tomb_paid_artifact": 0}
        await R.RoutineTask(game, "fixed", tmp_path / "p.json").run(context("routine_fixed", params))
        payload = next(p for op, p in game.calls if op == "tomb_quick_run")
        assert payload["paid"] == {"sanshi": 2, "artifact": 0}
        # 旧配置只有合并的 tomb_paid_times：两边都沿用它。
        legacy = context("routine_fixed")
        legacy_params = {k: v for k, v in legacy.task.params.items() if not k.startswith("tomb_paid_")}
        object.__setattr__(legacy.task, "params", {**legacy_params, "tomb_paid_times": 1})
        game.calls.clear()
        await R.RoutineTask(game, "fixed", tmp_path / "q.json").run(legacy)
        payload = next(p for op, p in game.calls if op == "tomb_quick_run")
        assert payload["paid"] == {"sanshi": 1, "artifact": 1}
    asyncio.run(run())


def test_salary_hourly_across_runs_and_shipping_once(tmp_path):
    async def run():
        game = FakeGame({"legion_salary": {"pending": True}})
        path = tmp_path / "daily.json"
        async def check():
            task = R.RoutineTask(game, "legion", path)
            items = task._items
            task._items = lambda p, c: [(k, fn) for k, fn in items(p, c) if k in ("salary", "shipping")]
            return await task.run(context("routine_legion"))
        assert (await check()).next_delay_seconds == 3600
        game.now += 3599
        assert (await check()).next_delay_seconds == 1
        game.now += 1
        game.responses["legion_salary"] = {"done": True}
        assert (await check()).status == "success"
        game.now += 3600
        assert (await check()).status == "success"
        assert [op for op, _ in game.calls] == ["legion_salary", "legion_shipping", "legion_salary"]
        game.now += 86400
        await check()
        assert len(game.calls) == 5
    asyncio.run(run())


def test_daily_energy_switch_reaches_game_and_can_be_reopened_same_day(tmp_path):
    async def run():
        game = FakeGame({"market_buy": {"bought": []}, "market_refresh": {"refreshed": False},
                         "market_lucky": {"bought": True}, "market_week_free": {"claimed": []},
                         "privilege_claim": lambda p: {"claimed": [], "failed": [], "skipped": [] if p["claim_energy"]
                                                       else [{"key": "month", "energy": 60, "reason": "攒体力"}]}})
        sent = lambda: [p["claim_energy"] for op, p in game.calls if op == "privilege_claim"]
        task = R.RoutineTask(game, "market", tmp_path / "p.json")
        off = {"claim_daily_energy": False}
        assert (await task.run(context("routine_market", off))).status == "success"
        await task.run(context("routine_market", off))
        assert sent() == [False]
        await task.run(context("routine_market"))
        assert sent() == [False, True]
    asyncio.run(run())
