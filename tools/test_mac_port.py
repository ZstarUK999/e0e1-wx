"""Mac 适配的离线测试：只测纯函数与平台分支，不碰真微信、不需要 Mac。"""
from __future__ import annotations

import json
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


# ── macOS 偏移自动检测路径 ──

def _darwin_config():
    return {
        "Version": 0,
        "Arch": {
            "arm64": {
                "LoadStartHookOffset": "0x4eaf634",
                "LoadStartHookOffset2": "0x7d822e8",
                "CDPFilterHookOffset": "0x7d7e7c4",
                "StructOffset": 1336,
            }
        },
    }


def test_mac_autodetect_script_is_shipped():
    from package.devtools import offset_autodetect

    assert offset_autodetect.script_path_for("mac").name == "darwin.js"
    assert offset_autodetect.script_path_for("mac").exists()
    assert offset_autodetect.script_path_for("win").name == "win32.js"


def test_mac_normalize_keeps_arch_table():
    from package.devtools import offset_autodetect

    normalized = offset_autodetect.normalize_detected_config(
        16512, _darwin_config(), platform_dir="mac")
    assert normalized["Version"] == 16512
    assert normalized["Arch"]["arm64"]["StructOffset"] == 1336
    assert normalized["Arch"]["arm64"]["LoadStartHookOffset2"] == "0x7d822e8"


def test_mac_normalize_rejects_bad_struct_offset():
    from package.devtools import offset_autodetect

    for broken in (0, 1337, -8, "1336"):
        config = _darwin_config()
        config["Arch"]["arm64"]["StructOffset"] = broken
        try:
            offset_autodetect.normalize_detected_config(1, config, platform_dir="mac")
        except RuntimeError as exc:
            assert "StructOffset" in str(exc)
        else:
            raise AssertionError(f"StructOffset={broken!r} 应该被拒绝")


def test_mac_normalize_rejects_missing_arch():
    from package.devtools import offset_autodetect

    try:
        offset_autodetect.normalize_detected_config(1, {"Version": 0}, platform_dir="mac")
    except RuntimeError as exc:
        assert "Arch" in str(exc)
    else:
        raise AssertionError("缺少 Arch 表应该报错")


def test_mac_autodetect_writes_into_mac_config_dir(tmp_path, monkeypatch):
    """Mac 上配置缺失时：走 darwin 检测并把结果写到 config/mac。"""
    from package.devtools import engine as engine_module, offset_autodetect

    monkeypatch.setattr(engine_module, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine_module.sys, "platform", "darwin")
    tools = tmp_path / "tools"
    tools.mkdir(parents=True)
    (tools / "hook.js").write_text("// @@CONFIG@@", encoding="utf-8")

    seen = {}

    def fake_detect(pid, timeout=180.0, frida=None, session=None, platform_dir="win"):
        seen["platform_dir"] = platform_dir
        return _darwin_config()

    class FakeDevice:
        def __init__(self):
            self.attaches = []

        def attach(self, pid):
            self.attaches.append(pid)
            return SimpleNamespace(detach=lambda: None,
                                   create_script=lambda content: _Script())

    class _Script:
        def on(self, *args):
            return None

        def load(self):
            return None

        def unload(self):
            return None

    class FakeFrida:
        def __init__(self):
            self.device = FakeDevice()

        def get_local_device(self):
            return self.device

    instance = engine_module.DebugEngine.__new__(engine_module.DebugEngine)
    instance.options = SimpleNamespace(channel="wechat", debug_port=9421)
    instance.logger = SimpleNamespace(info=lambda *a: None, error=lambda *a: None)
    instance._status_callbacks = []
    instance.status = {}
    instance._load_frida = lambda: FakeFrida()
    instance._find_wmpf_pids_darwin = lambda: ([4321], 16512)
    monkeypatch.setattr(offset_autodetect, "detect_offsets_sync", fake_detect)

    # 配置一开始不存在，引擎应该自己检测、归一化并写进 config/mac。
    config_path = tools / "config" / "mac" / "addresses.16512.json"
    assert not config_path.exists()
    engine_module.DebugEngine._start_frida_sync(instance)

    assert seen.get("platform_dir") == "mac"
    assert config_path.exists()
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert data["Version"] == 16512 and "arm64" in data["Arch"]


def test_find_wmpf_pids_darwin_ignores_process_name(tmp_path, monkeypatch):
    """Frida 把 WMPF 主进程报成 "WeChat"，和微信主进程重名；只能按路径挑。"""
    bundle = tmp_path / "WeChat.app/Contents/MacOS/WeChatAppEx.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleVersion": "4.16512"}))
    exe = str(bundle / "Contents/MacOS/WeChatAppEx")
    helper = str(bundle / "Contents/Frameworks/WeChatAppEx Helper.app/Contents/MacOS/WeChatAppEx Helper")
    gpu = str(bundle / "Contents/Frameworks/WeChatAppEx Helper (GPU).app/Contents/MacOS/WeChatAppEx Helper (GPU)")

    def proc(pid, name, path, ppid):
        return SimpleNamespace(pid=pid, name=name, parameters={"path": path, "ppid": ppid})

    # 三个进程名字全是 WeChat（主进程被 WMPF 改名），只有路径能区分。
    listing = [proc(10, "WeChat", str(tmp_path / "WeChat.app/Contents/MacOS/WeChat"), 1),
               proc(20, "WeChat", exe, 10),
               proc(21, "WeChat", helper, 20),
               proc(22, "WeChat", gpu, 20)]
    device = SimpleNamespace(enumerate_processes=lambda scope: listing)
    engine = DebugEngine.__new__(DebugEngine)
    engine.logger = SimpleNamespace(info=lambda *_: None)
    engine._load_frida = lambda: SimpleNamespace(get_local_device=lambda: device)
    assert engine._find_wmpf_pids_darwin() == ([20], 16512)


def test_is_mac_wmpf_main_path_only():
    assert DebugEngine._is_mac_wmpf_main("/Applications/WeChat.app/Contents/MacOS/WeChatAppEx.app/Contents/MacOS/WeChatAppEx")
    assert not DebugEngine._is_mac_wmpf_main(
        "/Applications/WeChat.app/Contents/MacOS/WeChatAppEx.app/Contents/Frameworks/WeChatAppEx Helper.app/Contents/MacOS/WeChatAppEx Helper")
    assert not DebugEngine._is_mac_wmpf_main("/Applications/WeChat.app/Contents/MacOS/WeChat")
    assert not DebugEngine._is_mac_wmpf_main("")


def test_mac_monitor_finds_packages_but_never_bulk_deletes(tmp_path, monkeypatch):
    from package.monitor import paths as monitor_paths
    from package.monitor.worker_files import MonitorFileMixin

    monkeypatch.setattr(sys, "platform", "darwin")
    root = monitor_paths.default_applet_packages_root(tmp_path)
    assert root == tmp_path / ("Library/Containers/com.tencent.xinWeChat/Data/Documents/"
                               "app_data/radium/Applet/packages")
    package = root / "wx6d5e82c174635a48/78/game.wxapkg"
    package.parent.mkdir(parents=True)
    package.write_bytes(b"x")
    worker = MonitorFileMixin()
    worker.home_dir = tmp_path
    # 配置成默认目录或别的目录，都要能找到微信的包。
    for configured in (root, tmp_path / "custom"):
        worker.root_path = str(configured)
        worker.prepare_root_path()
        assert list(worker.snapshot_dirs()[str(root)]) == ["wx6d5e82c174635a48/78"]
    assert package.is_file()


def test_windows_monitor_paths_unchanged(tmp_path, monkeypatch):
    from package.monitor import paths as monitor_paths

    monkeypatch.setattr(sys, "platform", "win32")
    radium = tmp_path / "AppData/Roaming/Tencent/xwechat/radium"
    assert monitor_paths.default_applet_packages_root(tmp_path) == radium / "Applet/packages"
    assert monitor_paths.default_users_root(tmp_path) == radium / "users"


def test_memory_diagnostics_match_runtime_processes(monkeypatch):
    from package.plugin_manager.runtime_memory import _is_wechat_runtime as match

    monkeypatch.setattr(sys, "platform", "darwin")
    bundle = "/Applications/WeChat.app/Contents/MacOS/WeChatAppEx.app/Contents"
    assert match("WeChatAppEx", bundle + "/MacOS/WeChatAppEx")
    assert match("WeApp", bundle + "/Frameworks/x/Helpers/WeApp.app/Contents/MacOS/WeApp")
    assert not match("WeChat", "/Applications/WeChat.app/Contents/MacOS/WeChat")
    monkeypatch.setattr(sys, "platform", "win32")
    assert match("WeChatAppEx.exe", r"C:\\x\\RadiumWMPF\\1\\WeChatAppEx.exe")
    assert not match("WeChatAppEx.exe", r"C:\\x\\WXWork\\RadiumWMPF\\WeChatAppEx.exe")
