"""微信代码自动提取的离线测试：用临时目录模拟 Mac 微信的包缓存。"""
from __future__ import annotations

import logging
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from package.plugin_manager import wechat_debug_export as export  # noqa: E402

APPID = 'wx6d5e82c174635a48'
MAC_PACKAGES = ('Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/'
                'radium/Applet/packages')


def wxapkg(name, content):
    """单文件明文 wxapkg。"""
    raw = name.encode()
    index_len = 4 + 4 + len(raw) + 8
    offset = 14 + index_len
    index = struct.pack('>II', 1, len(raw)) + raw + struct.pack('>II', offset, len(content))
    return struct.pack('>BIIIB', 0xBE, 0, index_len, len(content), 0xED) + index + content


def put(folder, name, inner):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(wxapkg(inner, b'code'))


def setup_mac(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(export.Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(export, 'repository_output', lambda: tmp_path / 'output')
    return tmp_path / MAC_PACKAGES / APPID


def test_mac_exports_latest_complete_package(tmp_path, monkeypatch):
    game = setup_mac(monkeypatch, tmp_path)
    put(game / '76', export.PACKAGES[0], '/game.js')  # 缺分包，不能选
    put(game / '78', export.PACKAGES[0], '/game.js')
    put(game / '78', export.PACKAGES[1], '/subpackages/game/game.js')
    export.WechatDebugExport(APPID).export_latest()
    assert [p.name for p in (tmp_path / 'output' / APPID).iterdir()] == ['78']
    assert export.complete(tmp_path / 'output' / APPID / '78')


def test_missing_package_warns_once(tmp_path, monkeypatch, caplog):
    setup_mac(monkeypatch, tmp_path)
    job = export.WechatDebugExport(APPID)
    with caplog.at_level(logging.WARNING, logger='plugin_manager'):
        job.export_latest()
        job.export_latest()
    assert sum('未找到完整的微信游戏包' in r.getMessage() for r in caplog.records) == 1


def test_windows_roots_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    assert export.package_roots(tmp_path)[0] == (
        tmp_path / 'AppData/Roaming/Tencent/xwechat/radium/Applet/packages')
