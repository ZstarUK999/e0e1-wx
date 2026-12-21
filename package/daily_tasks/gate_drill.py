"""堵门本地演练：用实战时保存的我方阵容在本地战场跑一局，出牌交给「PVE辅助 → 自动堵门」。

不打开鬼门关或诡道深渊入口，不消耗次数，不上报成绩，不领取奖励。没有本地阵容时直接说明，不回退实战。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

KINDS = {"gate": "鬼门关", "abyss": "诡道深渊", "zhongkui": "钟馗伏魔普通版"}
LOG = logging.getLogger("plugin_manager")


def book_names():
    from package.plugin_manager.battle_assist import BOOKS
    return {str(book): name for book, name, _ in BOOKS} | {"111100": "十绝阵"}


def describe(status) -> str:
    """把一场堵门的摘要写成一行中文。拿不到的指标写“未知”。"""
    if not isinstance(status, dict):
        return "没有堵门数据（未开启自动堵门或战斗未开始）"
    unknown = "未知"
    names = book_names()

    def value(key, fmt="{}"):
        v = status.get(key)
        return unknown if v is None else fmt.format(v)

    books = status.get("books") or {}
    casts = "、".join(f"{names.get(str(k), k)}×{n}" for k, n in sorted(books.items(), key=lambda x: -x[1])) or "无"
    result = status.get("result")
    settle = unknown if result is None else ("胜利" if result.get("win") else "失败")
    idle = status.get("idleLongest")
    idle_text = unknown if idle is None else f"{idle}秒" + (f"（{status['idleReason']}）" if status.get("idleReason") else "")
    parts = [
        f"战斗{value('time')}秒",
        f"手牌{value('hand')}/{value('capacity')}（平均{value('avgHand')}）",
        f"合成{value('merges')}次",
        f"满手损失{value('fullLoss')}次（按倒计时推算）",
        f"符能{value('energy')}",
        f"天书确认：{casts}",
        f"符咒法器{value('cardCasts')}次",
        f"鬼仆{value('petUses')}次",
        f"最长可放未放{idle_text}",
        f"预测命中{value('accuracy')}",
    ]
    if status.get("type") == 6:
        parts.append(f"斩杀{value('cuts')}次")
    parts.append(f"结算{settle}")
    for key in ("petWarning", "stopped"):
        if status.get(key):
            parts.append(str(status[key]))
    return "，".join(parts)


class GateDrillTask:
    def __init__(self, game, directory):
        self.game = game
        self.directory = Path(directory)

    def _snapshot_path(self, role, kind):
        return self.directory / "gate-training" / f"{role}-{kind}.json"

    def _save_snapshot(self, role, kind, data):
        if not isinstance(data, dict) or str((data.get("leftTeam") or {}).get("roleId")) != str(role):
            return
        try:
            path = self._snapshot_path(role, kind)
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            temp.replace(path)
        except (OSError, ValueError, TypeError):
            LOG.warning("保存堵门演练阵容失败")

    def _log(self, kind):
        """逐次轮询落盘，断线时保留已收到的回执。"""
        folder = self.directory / "gate-logs"
        path = folder / f"{kind}-training-{time.time_ns()}.jsonl"
        state = {"enabled": True}

        def write(event, **data):
            if not state["enabled"]:
                return
            try:
                folder.mkdir(parents=True, exist_ok=True)
                line = json.dumps(dict(event=event, timestamp=time.time(), **data),
                                  ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                with path.open("a", encoding="utf8") as stream:
                    stream.write(line + "\n")
            except (OSError, ValueError, TypeError) as exc:
                state["enabled"] = False
                LOG.warning("堵门演练日志写入失败，继续本局：%s", exc)
        return path, write

    async def run(self, kind, stop_requested, *, speed=3) -> str:
        if kind not in KINDS:
            return "不支持的演练类型"
        name = KINDS[kind]
        clock = await self.game.routine_clock()
        role = clock.get("role_id")
        if not isinstance(role, int) or role <= 0:
            return "无法确认当前角色，未开始演练"
        try:
            snapshot = json.loads(self._snapshot_path(role, kind).read_text(encoding="utf8"))
        except (OSError, ValueError):
            snapshot = None
        # 还没打过本模式实战时，借本角色的首领演练阵容（只用我方阵容，关卡用默认）。
        try:
            fallback = json.loads((self.directory / "boss-training" / f"{role}.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            fallback = None
        call = self.game.transport.call
        path, write = self._log(kind)
        LOG.info("堵门演练日志：%s", path)
        args = dict(kind=kind, role=str(role), manual=True)
        write("start", schema=1, kind=kind, speed=speed, saved_snapshot=snapshot is not None)
        try:
            result = await call("routine_gate_train", {**args, "speed": speed, "snapshot": snapshot, "fallback": fallback})
            write("routine_gate_train", **{k: v for k, v in result.items() if k != "snapshot"})
            if result.get("source"):
                LOG.info("堵门演练 %s 阵容来源：%s", name, result["source"])
            if result.get("snapshot"):
                self._save_snapshot(role, kind, result["snapshot"])
            next_log = 0.0
            while result.get("state") == "running":
                if stop_requested():
                    result = await call("routine_gate_stop", args)
                    write("routine_gate_stop", **result)
                    return f"{name}：已停止本地演练；{describe(result.get('status'))}"
                await asyncio.sleep(1)
                result = await call("routine_gate_poll", args)
                write("routine_gate_poll", **result)
                status = result.get("status") or {}
                if (status.get("time") or -1) >= next_log:
                    next_log = status["time"] + 15
                    LOG.info("堵门演练 %s：%s", name, describe(status))
            message = result.get("message") or "未完成本地演练"
            write("end", message=message)
            return f"{name}：{message}；{describe(result.get('status'))}"
        except BaseException as exc:
            write("interrupted", error=str(exc) or type(exc).__name__)
            raise
