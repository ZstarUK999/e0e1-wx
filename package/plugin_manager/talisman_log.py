"""符咒自动管理的逐场记录：丢了哪张牌、当时为什么没腾位、哪张没打出去，以及每场汇总。

与插件日志同目录的 talisman-logs/<日期>.jsonl；写失败只告警一次，不影响战斗。
"""
from __future__ import annotations

import json
import logging
import time

from .paths import default_config_path, log_path

LOG = logging.getLogger("plugin_manager")
_failed = False


def record(rows, cursor: int) -> int:
    """写入新记录，返回最新序号。"""
    global _failed
    rows = [row for row in rows or [] if isinstance(row, dict) and isinstance(row.get("seq"), (int, float))
            and row["seq"] > cursor] if isinstance(rows, list) else []
    if not rows:
        return cursor
    for row in rows:
        if row.get("event") == "summary":
            LOG.info("符咒自动管理：本场打出 %s 张，合成 %s 次；满手作废：定时抽牌 %s 张、怪物掉落 %s 张；未被接受 %s 次；射程内没怪时腾位 %s 次",
                     row.get("cards"), row.get("merges"), row.get("lostTimed"), row.get("lostDrop"), row.get("rejected"), row.get("far"))
    if not _failed:
        try:
            folder = log_path(default_config_path()).parent / "talisman-logs"
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / (time.strftime("%Y%m%d") + ".jsonl")).open("a", encoding="utf8") as stream:
                for row in rows:
                    stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        except (OSError, RuntimeError) as exc:
            _failed = True
            LOG.warning("符咒自动管理记录写入失败：%s", exc)
    return int(max(row["seq"] for row in rows))
