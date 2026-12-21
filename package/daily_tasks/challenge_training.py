"""消耗挑战次数的组合任务只在本地跑流程样例。本模块不接受真实游戏连接。"""
from contextlib import nullcontext
from types import SimpleNamespace

from .arena import ArenaTask
from .tombs import TombRaidTask
from .scheduler import TaskResult
from . import routine_items

LOCAL_CHALLENGES = frozenset({
    "arena", "artifact_raid", "sanshi_raid", "routine_fixed", "routine_legion",
})


class TrainingGame:
    def __init__(self):
        self.remaining = 1
        self.actions = []

    def transaction(self, _):
        return nullcontext()

    async def home(self):
        pass

    async def arena_state(self):
        return dict(tickets=self.remaining, refresh_remaining=0,
                    targets=[dict(id=i, rank=i) for i in range(1, 4)])

    async def arena_challenge(self, target):
        self.remaining -= 1
        self.actions.append(f"斗法选择样例第{target}名")
        return dict(confirmed=True, win=True)

    async def tomb_state(self, kind):
        return dict(ready=True, raid_remaining=self.remaining)

    async def tomb_targets(self, kind, mode, **kwargs):
        return [dict(id=i, site_num=n) for i, n in enumerate((20, 16, 8), 1)]

    async def tomb_raid(self, kind, target):
        self.remaining -= 1
        self.actions.append(f"盗掠样例目标{target}")
        return dict(confirmed=True, win=True)

    async def catalog(self, eye):
        return dict(eye=eye, sanshi=[1], magic=[dict(artifact=1, plan=1)])

    async def capture(self):
        return dict(selection=dict(eye=1, sanshi=1, artifact=1, plan=1), formation=[1])

    async def set_eye(self, eye):
        self.actions.append(f"切换阵眼至{eye}")

    async def optimize(self):
        return dict(choice=dict(sanshi=1, artifact=1, plan=1), gold=0)

    async def restore(self, original):
        self.actions.append("恢复阵容")
        return original

    async def routine_call(self, op, args):
        if op == "black_fog_state":
            return dict(left=3)
        if op == "cross_arena_members":
            return dict(stage=3, signed_up=True, stage_at={"4": 1800000030})
        title = {"five_prison_run": "五行狱", "black_fog_run": "黑雾之境",
                 "legion_shipping": "货舫", "cross_arena_run": "巅峰斗法",
                 "ghost_gate_run": "鬼门关", "tomb_quick_run": "墓葬快速收获"}[op]
        self.actions.append(title)
        return dict(done=True, message=title, challenged=1, bought=0)


async def run_training(ctx, extra):
    game = TrainingGame()
    key = ctx.task.task_id
    if key == "arena":
        await ArenaTask(game).run(ctx, force_trigger=True)
    elif key in ("sanshi_raid", "artifact_raid"):
        await TombRaidTask(game, key.split("_")[0]).run(ctx, force_trigger=True)
    elif key in ("routine_fixed", "routine_legion"):
        clock = dict(server_now=1800000000)
        task = SimpleNamespace(node=key.removeprefix("routine_"), game=game,
                               params={**extra, **ctx.task.params})
        for name, run in routine_items.item_runners(task, None, ctx):
            if ctx.stop_requested():
                break
            if name in {"five_prison", "black_fog", "tomb_quick", "shipping", "ghost_gate", "cross_arena"}:
                await run(clock)
    else:
        raise ValueError("不支持的挑战演练")
    steps = " → ".join(game.actions) or "没有符合条件的样例目标"
    return TaskResult("success", "本地流程演练（样例数据，无实战）：" + steps)
