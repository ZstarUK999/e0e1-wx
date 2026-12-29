"""推关复盘记录落盘：每局一个文件、重取不重复、插件重启后接着写、主轮询分批取完。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from package.plugin_manager import stage_log


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(stage_log, "folder", lambda: tmp_path)
    monkeypatch.setattr(stage_log, "_written", {})
    monkeypatch.setattr(stage_log, "_failed", False)
    return tmp_path


def rows(match, start, count):
    return [{"seq": start + i, "m": match, "e": "state", "t": i} for i in range(count)]


def lines(path):
    return [json.loads(x)["seq"] for x in path.read_text(encoding="utf8").splitlines()]


def test_one_file_per_match_and_no_duplicates(folder, monkeypatch):
    first = rows("1798515507000-10105", 100, 3)
    assert stage_log.record(first, 0) == 102
    assert stage_log.record(first + rows("1798516507000-10106", 200, 2), 102) == 201
    monkeypatch.setattr(stage_log, "_written", {})  # 插件重启，游戏里还是同一批记录
    stage_log.record(first + rows("1798515507000-10105", 103, 1), 0)
    files = sorted(folder.glob("*.jsonl"))
    assert [p.stem.rsplit("-", 1)[1] for p in files] == ["10105", "10106"]
    assert lines(files[0]) == [100, 101, 102, 103]


def test_bad_match_id_never_becomes_a_path(folder):
    assert stage_log.record([{"seq": 1, "m": "../../x-1", "e": "end"}, "x"], 0) == 0
    assert stage_log.record(None, 5) == 5
    assert not list(folder.iterdir())


def test_runtime_drains_in_batches(folder):
    from package.plugin_manager.runtime import PluginRuntime
    data = rows("1798515507000-10105", 1, 450)
    calls = []

    async def getter(cursor):
        calls.append(cursor)
        return [r for r in data if r["seq"] > cursor][:200]

    fake = SimpleNamespace(transport=SimpleNamespace(stage_log=getter), _stage_cursor=0, _next_stage_log=0)
    asyncio.run(PluginRuntime._sync_stage_log(fake, {"battle_assist": {"stage_auto": False}}))
    assert calls == []
    asyncio.run(PluginRuntime._sync_stage_log(fake, {"battle_assist": {"stage_auto": True}}))
    assert calls == [0, 200, 400] and fake._stage_cursor == 450
    assert len(lines(next(folder.glob("*.jsonl")))) == 450
