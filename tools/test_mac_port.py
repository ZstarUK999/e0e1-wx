"""Mac 适配的离线测试：只测纯函数与平台分支，不碰真微信、不需要 Mac。"""
from __future__ import annotations

import plistlib
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from package.devtools.engine import DebugEngine  # noqa: E402
from package.plugin_manager import paths, session  # noqa: E402


def test_mac_wmpf_version_parsing():
    assert DebugEngine._mac_wmpf_version("1.11633.4") == 11633
    assert DebugEngine._mac_wmpf_version("4.1.0.19087") == 19087
    assert DebugEngine._mac_wmpf_version("abc") == 0


def test_mac_info_plist_from_process_path(tmp_path):
    bundle = tmp_path / "WeChat.app/Contents/MacOS/WeChatAppEx.app"
    (bundle / "Contents/MacOS").mkdir(parents=True)
    plist = bundle / "Contents/Info.plist"
    plist.write_bytes(plistlib.dumps({"CFBundleVersion": "1.11633.4"}))
    found = DebugEngine._mac_info_plist(str(bundle / "Contents/MacOS/WeChatAppEx"))
    assert found == plist


def test_find_wmpf_pids_darwin_picks_parent(tmp_path, monkeypatch):
    bundle = tmp_path / "WeChat.app/Contents/MacOS/WeChatAppEx.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleVersion": "1.11633.4"}))
    exe = str(bundle / "Contents/MacOS/WeChatAppEx")
    helper = str(bundle / "Contents/Frameworks/WeChatAppEx Helper.app/Contents/MacOS/WeChatAppEx Helper")

    def proc(pid, name, path, ppid):
        return SimpleNamespace(pid=pid, name=name, parameters={"path": path, "ppid": ppid})

    listing = [proc(10, "WeChat", str(tmp_path / "WeChat.app/Contents/MacOS/WeChat"), 1),
               proc(20, "WeChatAppEx", exe, 10),
               proc(21, "WeChatAppEx Helper", helper, 20),
               proc(22, "WeChatAppEx Helper", helper, 20)]
    device = SimpleNamespace(enumerate_processes=lambda scope: listing)
    engine = DebugEngine.__new__(DebugEngine)
    engine.logger = SimpleNamespace(info=lambda *_: None)
    engine._load_frida = lambda: SimpleNamespace(get_local_device=lambda: device)
    assert engine._find_wmpf_pids_darwin() == ([20], 11633)


def test_mac_wechat_process_match():
    assert session._is_mac_wmpf("WeChatAppEx", "/Applications/WeChat.app/Contents/MacOS/WeChatAppEx.app/x")
    assert not session._is_mac_wmpf("WeChatAppEx", "/Applications/WeCom.app/x")


def test_mac_log_path_outside_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "e0e1.app/Contents/MacOS/e0e1"))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert paths.log_path(tmp_path / "plugins.json") == \
        Path.home() / "Library/Logs/e0e1-wx-plugins" / paths.LOG_FILE_NAME
