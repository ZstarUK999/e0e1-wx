"""自动挑战按游戏记的已用次数把免费次数打满。手动测试仅从本地阵容创建演练，不写正式记录。"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path

from .progress import _today
from .scheduler import ExecutionUncertain, RetryableTaskError, TaskResult

BOSSES = {"ship": "黄泉货舫", "spider": "山蜘蛛", "dragon": "跨服真龙"}
# 未给该角色设置出战配置时，只要求紫金翎（没穿会在进场前自动穿上，打完换回）。
DEFAULT_LOADOUT = {"zijin": True}


def role_loadout(params, role):
    return dict((params.get("loadouts") or {}).get(str(role)) or DEFAULT_LOADOUT)


class BossDailyTask:
    def __init__(self, game, directory):
        self.game = game
        self.directory = Path(directory)

    @contextmanager
    def _battle_log(self, args, attempt=0):
        """逐次轮询落盘，断线时保留已收到的回执，不写阵容原文。"""
        folder = self.directory.parent / "boss-logs" / args["role"] / args["day"]
        mode = "training" if args["manual"] else f"live-{attempt}"
        path = folder / f"{args['kind']}-{mode}-{time.time_ns()}.jsonl"
        log = logging.getLogger("plugin_manager")
        enabled = True

        def write(event, **data):
            nonlocal enabled
            if not enabled:
                return
            try:
                folder.mkdir(parents=True, exist_ok=True)
                line = json.dumps(dict(event=event, timestamp=time.time(), **data),
                                  ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                with path.open("a", encoding="utf8") as stream:
                    stream.write(line + "\n")
            except (OSError, ValueError, TypeError) as exc:
                enabled = False
                log.warning("首领日志写入失败，继续本局：%s", exc)

        async def record(op, payload):
            result = await self.game.transport.call(op, payload)
            write(op, **{k: v for k, v in result.items() if k != "snapshot"})
            return result

        write("start", schema=1, kind=args["kind"], mode=mode, loadout=args.get("loadout"))
        if enabled:
            log.info("首领对局日志：%s", path)
        try:
            yield record
        except BaseException as exc:
            write("interrupted", error=str(exc) or type(exc).__name__)
            raise
        else:
            write("end")

    def _snapshot_path(self, role):
        return self.directory.parent / "boss-training" / f"{role}.json"

    def _save_snapshot(self, role, data):
        if not isinstance(data, dict) or str((data.get("leftTeam") or {}).get("roleId")) != str(role):
            return
        try:
            path = self._snapshot_path(role)
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            temp.replace(path)
        except (OSError, ValueError, TypeError):
            logging.getLogger("plugin_manager").warning("保存首领演练快照失败")

    # ── 傀儡装：进场前换上紫金翎，打完换回。原装先落盘，崩溃后下一轮仍能换回 ──
    def _gear_path(self, role):
        return self.directory / str(role) / "gear.json"

    async def _wear(self, args, gear):
        """穿上紫金翎；返回不能穿的原因，成功返回空串。"""
        path = self._gear_path(args["role"])
        if gear.get("from"):
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps({"id": gear["id"], "from": gear["from"]}), encoding="utf8")
            temp.replace(path)
        result = await self.game.transport.call("routine_boss_wear", {**args, "id": gear["id"]})
        if not result.get("done"):
            path.unlink(missing_ok=True)
            return result.get("message") or "紫金翎未能穿上"
        logging.getLogger("plugin_manager").info("首领进场前已换上傀儡装：%s", result.get("name"))
        return ""

    async def _restore_gear(self, role, day):
        """换回原来的傀儡装；没换过返回空串。玩家中途自己换过就保留玩家的选择。"""
        path = self._gear_path(role)
        try:
            gear = json.loads(path.read_text(encoding="utf8"))
            args = {"role": str(role), "day": day, "id": int(gear["from"]), "expect": int(gear["id"])}
        except FileNotFoundError:
            return ""
        except (OSError, ValueError, TypeError, KeyError):
            path.unlink(missing_ok=True)
            return "原傀儡装记录损坏，请手动换回"
        try:
            result = await self.game.transport.call("routine_boss_wear", args)
        except RetryableTaskError as exc:
            return f"原傀儡装暂未换回，下一轮再试（{exc}）"
        path.unlink(missing_ok=True)
        if not result.get("done"):
            return "原傀儡装未换回，请手动更换：" + (result.get("message") or "未知原因")
        if result.get("changed"):
            return ""
        return "已换回傀儡装" + str(result.get("name") or "")

    async def _train(self, ctx, role, day):
        kind = next((key for key in BOSSES if ctx.task.params.get(key)), None)
        if not kind or ctx.stop_requested():
            return TaskResult("skipped", "未选择首领或已停止")
        try:
            snapshot = json.loads(self._snapshot_path(role).read_text(encoding="utf8"))
        except (OSError, ValueError):
            return TaskResult("skipped", "没有本角色的本地首领阵容快照，未发起正式挑战")
        args = dict(kind=kind, role=str(role), day=day, manual=True)
        call = self.game.transport.call
        log = logging.getLogger("plugin_manager")
        # 演练用快照阵容，不受当前装备影响；这里只核对当前装备，供正式挑战前参考。
        check = ""
        try:
            state = await call("routine_boss_loadout", {"expected": role_loadout(ctx.task.params, role)})
            problems = (state or {}).get("problems") or []
            gear = [p for p in problems if "紫金翎" in p]
            problems = [p for p in problems if p not in gear]
            check = "；出战配置核对：" + ("通过" if not problems else "不符（正式挑战会跳过）" + "，".join(problems))
            if gear:
                check += "；未穿紫金翎，正式挑战前会自动换上"
            log.info("首领出战配置核对%s", check[8:])
        except Exception as exc:
            log.warning("首领出战配置读取失败：%s", exc)
        with self._battle_log(args) as record:
            return await self._play_training(ctx, args, snapshot, check, record)

    async def _play_training(self, ctx, args, snapshot, check, call):
        kind = args["kind"]
        log = logging.getLogger("plugin_manager")
        result = await call("routine_boss_train", {**args, "snapshot": snapshot})
        deadline = time.monotonic() + 420
        next_log = 0
        while result.get("state") == "running":
            if ctx.stop_requested() or time.monotonic() >= deadline:
                await call("routine_boss_stop", args)
                return TaskResult("skipped", "已停止本地演练")
            await asyncio.sleep(1)
            result = await call("routine_boss_poll", args)
            for event in result.get("events") or []:
                log.debug("首领演练施放：%s", event)
            sample = result.get("sample") or {}
            if sample.get("time", -1) >= next_log:
                next_log = sample["time"] + 15
                log.info("本地演练 %s %.1f秒，符能%s，手牌%d/%d，合成%d次，天书%d次，出牌%d次，鬼仆%d次，%s",
                         BOSSES[kind], sample["time"], sample["energy"], sample["hand"], sample["capacity"],
                         sample["merges"], result["books"], result["cards"], result["petUses"],
                         result.get("warning") or sample["reason"])
        return TaskResult("success" if result.get("state") == "done" else "skipped",
                          BOSSES[kind] + "：" + (result.get("message") or "未完成本地演练") + check)

    async def run(self, ctx, *, force_trigger=False):
        clock = await self.game.routine_clock()
        role, now = clock.get("role_id"), clock.get("server_now")
        if not isinstance(role, int) or role <= 0 or not now:
            raise ExecutionUncertain("无法确认首领对战角色和日期")
        day = _today(now)
        if force_trigger:
            return await self._train(ctx, role, day)
        result = await self._challenge(ctx, role, day)
        # 每局打完就换回，免得中间穿插的斗法等任务用错装备；结果未知时不碰界面，留到下一轮。
        note = await self._restore_gear(role, day)
        if not note:
            return result
        logging.getLogger("plugin_manager").info("首领对战：%s", note)
        return replace(result, message=result.message + "；" + note)

    async def _leave(self, kind, args):
        """准备好但不打了：真龙停在酆都战场里，通用的回大厅关不掉，由运行时退出。"""
        if kind == "dragon":
            await self.game.transport.call("routine_boss_stop", args)
        await self.game.home()

    async def _challenge(self, ctx, role, day):
        folder = self.directory / str(role) / day
        call = self.game.transport.call
        notes = []
        for kind, name in BOSSES.items():
            if not ctx.task.params.get(kind) or ctx.stop_requested():
                continue
            # 首领取最好成绩，免费次数全部打完。第几次、还能不能打只看游戏记的已用次数；
            # 游戏自己会拦超出的次数，本地回执只是记录，不拦截。
            args = {"kind": kind, "role": str(role), "day": day, "manual": False,
                    "loadout": role_loadout(ctx.task.params, role)}
            ready = await call("routine_boss_prepare", args)
            if ready.get("wear") and not ctx.stop_requested():
                problem = await self._wear(args, ready["wear"])
                ready = {"message": problem} if problem else await call("routine_boss_prepare", args)
                if ready.get("wear"):
                    ready = {"message": "紫金翎穿上后又被换下，未进场"}
            if not ready.get("ready"):
                notes.append(name + "：" + ready.get("message", "暂未开放"))
                continue
            attempt, limit = ready.get("attempt"), ready.get("limit")
            if not isinstance(attempt, int) or attempt < 1:
                await self._leave(kind, args)
                raise ExecutionUncertain(name + "：无法确认今天第几次挑战")
            name = f"{name}第{attempt}/{limit}次" if isinstance(limit, int) else f"{name}第{attempt}次"
            receipt = folder / f"{kind}-{attempt}.txt"
            if ctx.stop_requested():
                await self._leave(kind, args)
                break
            folder.mkdir(parents=True, exist_ok=True)
            receipt.write_text("已进场，结算未确认", encoding="utf8")
            try:
                with self._battle_log(args, attempt) as record:
                    result = await record("routine_boss_start", args)
                    deadline = time.monotonic() + 420
                    while result.get("state") == "running":
                        if ctx.stop_requested() or time.monotonic() >= deadline:
                            await record("routine_boss_stop", args)
                            raise ExecutionUncertain(name + "已停止自动操作，请手动完成本局")
                        await asyncio.sleep(1)
                        result = await record("routine_boss_poll", args)
                        if result.get("snapshot"):
                            self._save_snapshot(role, result["snapshot"])
                    if result.get("state") != "done":
                        raise ExecutionUncertain(result.get("message") or "没有结算回执")
            except Exception as exc:
                if kind == "dragon":
                    # 还没点到挑战就出错时，由运行时退出战场；已进场则只停止自动操作。
                    with suppress(Exception):
                        await call("routine_boss_stop", args)
                raise ExecutionUncertain(f"{name}：{exc}") from exc
            message = result.get("message") or "已结算"
            receipt.write_text(message, encoding="utf8")
            notes.append(name + "：" + message)
            # 每轮只占用一场；在下一场前将调度权交还，允许停止或更新设置。
            return TaskResult("success", "；".join(notes), 2, safe_to_resume=True)
        return TaskResult("skipped", "；".join(notes) or "未选择首领或已停止")

