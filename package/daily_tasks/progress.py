"""按游戏日缓存的节点完成记录：只用于跳过，不作为执行依据。

记录键为「角色ID + 游戏日（北京时间日期）」，跨天或换角色整体失效。小项状态只有两种：
done（当天已完成）与 skip（当天条件不满足，跳过）。执行前仍由游戏实时数据做最终判断，
缓存命中只是少走一次检查。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

from .scheduler import BEIJING

LOG = logging.getLogger("plugin_manager.routine")

DONE = "done"
SKIP = "skip"
VALID = (DONE, SKIP)


def _today(server_now: float | None) -> str:
    """游戏日：取服务器时间按北京时间换算的日期（跨天实测是北京时间 0 点）；拿不到就用本机时间。"""
    if type(server_now) in (int, float) and server_now > 0:
        return datetime.fromtimestamp(float(server_now), BEIJING).date().isoformat()
    return datetime.now(BEIJING).date().isoformat()


class DailyProgress:
    """一个角色一天的节点记录；文件损坏只会丢掉缓存，不影响执行。"""

    def __init__(self, path: Path, role_id: int = 0, game_day: str = ""):
        self.path = Path(path)
        self.role_id = int(role_id or 0)
        self.game_day = game_day or ""
        self.nodes: dict[str, dict[str, str]] = {}
        self.salary_check_at = 0.0
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            LOG.warning("每日完成缓存读取失败，按空缓存处理：%s", exc)
            return
        if not isinstance(raw, dict):
            return
        if raw.get("role_id") != self.role_id or raw.get("game_day") != self.game_day:
            LOG.info("每日完成缓存已跨天或换角色，重新开始：%s → %s", raw.get("game_day"), self.game_day)
            return
        due = raw.get("salary_check_at")
        if type(due) in (int, float):
            self.salary_check_at = due
        nodes = raw.get("nodes")
        if isinstance(nodes, dict):
            self.nodes = {str(k): {str(i): v for i, v in items.items() if v in VALID}
                          for k, items in nodes.items() if isinstance(items, dict)}

    def get(self, node: str, item: str) -> str:
        return self.nodes.get(node, {}).get(item, "")

    def mark(self, node: str, item: str, state: str) -> None:
        if state not in VALID:
            raise ValueError(f"未知的完成状态：{state}")
        if self.get(node, item) == state:
            return
        self.nodes.setdefault(node, {})[item] = state
        self._save()

    def clear(self, node: str) -> None:
        changed = self.nodes.pop(node, None) is not None
        if node == "legion" and self.salary_check_at:
            self.salary_check_at = 0.0
            changed = True
        if changed:
            self._save()

    def defer_salary(self, until: float) -> None:
        self.salary_check_at = until
        self._save()

    def _save(self) -> None:
        payload = {"role_id": self.role_id, "game_day": self.game_day, "nodes": self.nodes, "salary_check_at": self.salary_check_at}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except OSError as exc:
            # 缓存写不进去只影响跳过效率，不该打断任务。
            LOG.warning("每日完成缓存写入失败：%s", exc)
