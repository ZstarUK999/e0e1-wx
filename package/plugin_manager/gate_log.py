"""自动堵门的逐场记录：把战斗诊断里的 gate-* 行另存一份 JSONL，方便按场核对。

与插件日志同目录的 gate-logs/<日期>.jsonl；写失败只告警一次，不影响战斗。
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

LOG = logging.getLogger("plugin_manager")
_failed = False


def _folder() -> Path | None:
    for logger in (LOG, logging.getLogger()):
        for handler in logger.handlers:
            name = getattr(handler, "baseFilename", None)
            if name:
                return Path(name).parent / "gate-logs"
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
