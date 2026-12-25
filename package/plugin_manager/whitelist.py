"""玩家白名单：正式版只放行名单里的游戏角色ID。

名单维护在 tools/config/players.json。源码运行直接读这份 JSON；打包时
build_exe.py 把它转成 whitelist_data.py 编进 exe，产物里不带明文 JSON，
玩家没法自己往名单里加号。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import sys

LOG = logging.getLogger('plugin_manager.whitelist')

PLAYERS_FILE = Path(__file__).resolve().parents[2] / "tools" / "config" / "players.json"


def parse(raw) -> frozenset[str]:
    """从 players.json 的内容取出ID集合；条目可以是字符串或 {"id": ...}。"""
    entries = raw.get("players") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise ValueError("players.json 缺少 players 列表")
    ids = set()
    for entry in entries:
        value = entry.get("id") if isinstance(entry, dict) else entry
        value = str(value or "").strip()
        if value:
            ids.add(value)
    return frozenset(ids)


def load_file(path: Path = PLAYERS_FILE) -> frozenset[str]:
    return parse(json.loads(path.read_text(encoding="utf-8")))


def allowed_ids() -> frozenset[str]:
    """源码下以 JSON 为准；打包后只认编进 exe 的名单，不读任何外部文件
    （否则玩家在 _internal 里放一份 players.json 就能覆盖）。拿不到名单就全部拒绝。"""
    if not getattr(sys, "frozen", False):
        if not PLAYERS_FILE.is_file():
            LOG.error('白名单文件不存在：%s', PLAYERS_FILE)
            return frozenset()
        try:
            return load_file()
        except (OSError, ValueError) as exc:
            LOG.error('白名单文件无法读取：%s', exc)
            return frozenset()
    try:
        from .whitelist_data import PLAYER_IDS
    except ImportError:
        LOG.error('产物里没有白名单数据')
        return frozenset()
    return frozenset(PLAYER_IDS)


def is_allowed(player_id: str) -> bool:
    return bool(player_id) and str(player_id) in allowed_ids()
