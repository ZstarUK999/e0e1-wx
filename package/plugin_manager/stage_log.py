"""自动推关的复盘记录：每局一个文件，与插件日志同目录的 stage-logs/<开局时间>-<关卡 id>.jsonl。

不自动清理；写失败只告警一次，不影响战斗。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from .paths import default_config_path, log_path

LOG = logging.getLogger("plugin_manager")
_failed = False
_written: dict[str, int] = {}  # 每局已写到的序号；插件重启后从文件末行恢复，避免重复写


def folder() -> Path:
    return log_path(default_config_path()).parent / "stage-logs"


def _last_seq(path: Path) -> int:
    last = 0
    if path.exists():
        for line in path.read_text(encoding="utf8").splitlines():
            try:
                last = max(last, int(json.loads(line)["seq"]))
            except (ValueError, KeyError, TypeError):
                continue  # 上次写到一半的残行
    return last


def _path(match: str) -> Path:
    start, stage = match.split("-")
    return folder() / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(int(start) / 1000))}-{stage}.jsonl"


def record(rows, cursor: int) -> int:
    """写入新记录，返回最新序号。"""
    global _failed
    rows = [row for row in rows if isinstance(row, dict) and isinstance(row.get("seq"), (int, float))
            and row["seq"] > cursor and re.fullmatch(r"\d{10,16}-\d{1,12}", str(row.get("m")))] if isinstance(rows, list) else []
    if not rows:
        return cursor
    matches: dict[str, list] = {}
    for row in rows:
        matches.setdefault(row["m"], []).append(row)
    for match, items in matches.items():
        if _failed:
            break
        try:
            path = _path(match)
            path.parent.mkdir(parents=True, exist_ok=True)
            if match not in _written:
                _written[match] = _last_seq(path)
            items = [row for row in items if row["seq"] > _written[match]]
            if not items:
                continue
            with path.open("a", encoding="utf8") as stream:
                for row in items:
                    stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            _written[match] = int(items[-1]["seq"])
        except (OSError, RuntimeError) as exc:
            _failed = True
            LOG.warning("自动推关记录写入失败：%s", exc)
            break
        for row in items:
            if row.get("e") == "end":
                result = {True: "胜利", False: "主动退出" if row.get("quit") else "失败"}.get(row.get("win"), "中途停止")
                LOG.info("自动推关：%s，用时 %s 秒，到第 %s/%s 波，剩余血量 %s%%，记录 %s",
                         result, row.get("t"), row.get("wave"), row.get("waves"), row.get("hp"), path.name)
    return int(max(row["seq"] for row in rows))
