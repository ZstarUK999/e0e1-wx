"""自动堵门的逐场记录：把战斗诊断里的 gate-* 行另存一份 JSONL，方便按场核对。

与插件日志同目录的 gate-logs/<日期>.jsonl；写失败只告警一次，不影响战斗。
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from .paths import default_config_path, log_path

LOG = logging.getLogger("plugin_manager")
_failed = False


def _folder() -> Path | None:
    # 文件 handler 挂在日志队列的监听器上，从 logger.handlers 找不到，直接按路径规则取。
    try:
        return log_path(default_config_path()).parent / "gate-logs"
    except RuntimeError:
        return None


def record(text: str) -> None:
    global _failed
    if _failed or '"stage":"gate-' not in text:
        return
    try:
        data = json.loads(text)
    except ValueError:
        return
    folder = _folder()
    if folder is None:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (time.strftime("%Y%m%d") + ".jsonl")
        with path.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError as exc:
        _failed = True
        LOG.warning("自动堵门记录写入失败：%s", exc)
