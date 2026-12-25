"""WMPF 偏移自动检测：本机出现没有现成配置的运行时版本时，用 frida 脚本现算偏移。

两条路径并行维护：

- Windows（``platform_dir="win"``）：``tools/wmpf_autodetect/win32.js``，产出新版
  ``MiniAppConfigStructOffsets`` 形状（flue.dll，x64）。
- macOS（``platform_dir="mac"``）：``tools/wmpf_autodetect/darwin.js``，产出
  ``LoadStartHookOffset2 + StructOffset`` 形状（WeChatAppEx Framework，arm64 / x64 均可）。

两边都通过同一套 ``RESULT_MESSAGE`` / ``ERROR_MESSAGE`` 与宿主通信。
"""
import json
import os
import tempfile
import threading
from pathlib import Path

AUTODETECT_DIR = Path(__file__).resolve().parents[2] / "tools" / "wmpf_autodetect"
AUTODETECT_SCRIPTS = {"win": "win32.js", "mac": "darwin.js"}
AUTODETECT_SCRIPT_PATH = AUTODETECT_DIR / AUTODETECT_SCRIPTS["win"]

RESULT_MESSAGE = "wmpf-offsets"
ERROR_MESSAGE = "wmpf-offsets-error"

REQUIRED_TOP_LEVEL_KEYS = (
    "LoadStartHookOffset",
    "CDPFilterHookOffset",
    "CastToJsonHookOffset",
    "MiniAppConfigStructOffsets",
)
REQUIRED_STRUCT_KEYS = (
    "LaunchConfigOffsets",
    "RemoteDebugConfigOffsets",
    "SceneOffset",
    "WebSocketURLStringOffset",
    "RemoteDebugModeOffset",
)
# macOS 的 hook.js darwin 分支用这几个字段。
REQUIRED_DARWIN_KEYS = (
    "LoadStartHookOffset",
    "LoadStartHookOffset2",
    "CDPFilterHookOffset",
    "StructOffset",
)
DARWIN_ARCHES = ("arm64", "x64")

_write_lock = threading.Lock()


def script_path_for(platform_dir: str = "win") -> Path:
    """返回该平台对应的自动检测脚本路径。

    Windows 仍返回模块级 ``AUTODETECT_SCRIPT_PATH``，方便测试替换该常量。
    """
    if platform_dir == "win":
        return AUTODETECT_SCRIPT_PATH
    name = AUTODETECT_SCRIPTS.get(platform_dir)
    if name is None:
        raise RuntimeError(f"未知平台的偏移自动检测：{platform_dir}")
    return AUTODETECT_DIR / name


def _normalize_darwin_config(version: int, config: dict) -> dict:
    """校验 macOS 脚本结果：必须是 {Arch: {arm64|x64: {...}}}，且字段齐全。"""
    table = config.get("Arch") or config.get("arch")
    if not isinstance(table, dict) or not table:
        raise RuntimeError("macOS 自动检测结果缺少 Arch 表")
    normalized = json.loads(json.dumps(config))
    normalized["Arch"] = {}
    picked = 0
    for key, entry in table.items():
        if key not in DARWIN_ARCHES:
            continue
        if not isinstance(entry, dict):
            raise RuntimeError(f"macOS 自动检测的 Arch.{key} 不是对象")
        missing = [name for name in REQUIRED_DARWIN_KEYS if name not in entry]
        if missing:
            raise RuntimeError(f"macOS 自动检测的 Arch.{key} 缺少字段：{', '.join(missing)}")
        struct_offset = entry["StructOffset"]
        if not isinstance(struct_offset, int) or struct_offset <= 0 or struct_offset % 8:
            raise RuntimeError(f"macOS 自动检测的 Arch.{key}.StructOffset 不合理：{struct_offset!r}")
        normalized["Arch"][key] = entry
        picked += 1
    if picked == 0:
        raise RuntimeError(f"macOS 自动检测结果里没有可用的架构：{sorted(table)}")
    normalized["Version"] = int(version)
    return normalized


def normalize_detected_config(version: int, config: dict, platform_dir: str = "win") -> dict:
    """把脚本算出的偏移整理成 hook.js 能直接吃的配置（补 Version + 校验形状）。"""
    if not isinstance(config, dict):
        raise RuntimeError(f"自动检测返回了非对象结果：{type(config).__name__}")
    if platform_dir == "mac":
        return _normalize_darwin_config(version, config)
    if "SceneOffsets" in config:
        # 老版链路（三个偏移的数组）不属于本副本支持的形状，避免写坏配置。
        raise RuntimeError("自动检测返回了 legacy 结构（SceneOffsets），本版本不支持")

    missing = [key for key in REQUIRED_TOP_LEVEL_KEYS if key not in config]
    if missing:
        raise RuntimeError(f"自动检测缺少字段：{', '.join(missing)}")

    struct = config.get("MiniAppConfigStructOffsets")
    if not isinstance(struct, dict):
        raise RuntimeError("自动检测的 MiniAppConfigStructOffsets 不是对象")
    missing_struct = [key for key in REQUIRED_STRUCT_KEYS if key not in struct]
    if missing_struct:
        raise RuntimeError(f"自动检测的 MiniAppConfigStructOffsets 缺少字段：{', '.join(missing_struct)}")

    normalized = json.loads(json.dumps(config))
    # tools/hook.js 用 config.Version 决定挂 flue.dll 还是 WeChatAppEx.exe，脚本自己不带。
    normalized["Version"] = int(version)
    return normalized


def config_path_for(version: int, platform_dir: str = "win") -> Path:
    """返回某个版本对应的配置文件路径。"""
    from package.devtools.engine import tools_root

    return tools_root() / "config" / platform_dir / f"addresses.{int(version)}.json"


def persist_addresses_config(version: int, config: dict, platform_dir: str = "win") -> Path:
    """原子写入 addresses.<version>.json，返回落盘路径。"""
    path = config_path_for(version, platform_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    with _write_lock:
        fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return path


def detect_offsets_sync(pid: int, timeout: float = 180.0, frida=None, session=None,
                        platform_dir: str = "win") -> dict:
    """挂到指定 WMPF 进程算出偏移；失败抛 RuntimeError（带脚本里的原始报错）。"""
    if frida is None:
        import frida as frida_module

        frida = frida_module

    script_path = script_path_for(platform_dir)
    if not script_path.exists():
        raise RuntimeError(f"自动检测脚本缺失：{script_path}")

    script_content = script_path.read_text(encoding="utf-8")
    owns_session=session is None
    if owns_session:session=frida.get_local_device().attach(int(pid))
    script = None
    try:
        script = session.create_script(script_content)
        collected: dict = {}
        done = threading.Event()

        def on_message(message, data) -> None:
            payload = message.get("payload", None)
            if not isinstance(payload, dict):
                return
            kind = payload.get("type")
            if kind == RESULT_MESSAGE:
                collected["config"] = payload.get("config")
                done.set()
            elif kind == ERROR_MESSAGE:
                collected["error"] = payload.get("error") or "unknown error"
                done.set()

        script.on("message", on_message)
        script.load()
        if not done.wait(timeout=float(timeout)):
            raise RuntimeError(f"自动检测超时（{timeout:.0f}s）")
    finally:
        if script is not None:
            try:
                script.unload()
            except Exception:
                pass
        if owns_session:
            try:
                session.detach()
            except Exception:
                pass

    if "config" not in collected:
        error = str(collected.get("error") or "脚本未返回结果")
        if "flue.dll is not loaded" in error:
            error += "（请先在微信里打开任意小程序，让 WMPF 加载 flue.dll 后重试）"
        raise RuntimeError(error)
    return collected["config"]
