"""符咒自动管理逐场记录：按序号去重、落盘、超时续取、关闭开关后仍取最后汇总。"""
import asyncio
import json
from types import SimpleNamespace

from package.plugin_manager import talisman_log
from package.plugin_manager.runtime import PluginRuntime


def _lines(tmp_path):
    return [json.loads(line) for path in (tmp_path / "talisman-logs").glob("*.jsonl")
            for line in path.read_text(encoding="utf8").splitlines()]


def test_poll_writes_each_row_once(monkeypatch, tmp_path):
    monkeypatch.setattr(talisman_log, "log_path", lambda config: tmp_path / "plugin_manager.log")
    monkeypatch.setattr(talisman_log, "_failed", False)
    rows, asked = [{"seq": 5, "event": "lost", "why": "射程内没有怪"}], []

    async def getter(cursor):
        asked.append(cursor)
        if len(asked) == 2:
            raise TimeoutError
        return rows

    fake = SimpleNamespace(transport=SimpleNamespace(talisman_log=getter), _next_talisman_log=0, _talisman_cursor=0)

    def poll(enabled):
        fake._next_talisman_log = 0
        asyncio.run(PluginRuntime._sync_talisman_log(fake, {"battle_assist": {"talisman": {"enabled": enabled}}}))

    poll(False)
    assert asked == []
    poll(True)
    rows.append({"seq": 6, "event": "summary", "cards": 3})
    poll(True)
    poll(False)
    poll(False)
    assert asked == [0, 5, 5, 6]
    assert [row["seq"] for row in _lines(tmp_path)] == [5, 6]


def test_bad_rows_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(talisman_log, "log_path", lambda config: tmp_path / "plugin_manager.log")
    assert talisman_log.record(None, 7) == 7
    assert talisman_log.record([{"event": "x"}, 3], 7) == 7
    assert not (tmp_path / "talisman-logs").exists()
