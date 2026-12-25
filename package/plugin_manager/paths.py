"""插件管理器的本地路径：配置、单实例锁与日志都放在同一目录下。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths

CONFIG_DIR_NAME = "e0e1-wx-plugins"
CONFIG_FILE_NAME = "plugins.json"
LOCK_FILE_NAME = "plugin-manager.lock"
LOG_FILE_NAME = "plugin_manager.log"


def config_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.GenericConfigLocation)
    if not base:
        raise RuntimeError("无法确定用户配置目录")
    return Path(base) / "e0e1" / CONFIG_DIR_NAME


def data_dir() -> Path | None:
    """插件数据目录（透视缓存、战报库、位置缓存）。

    Windows 上 GenericConfigLocation 就是 %LOCALAPPDATA%，与旧版直接拼 LOCALAPPDATA 的位置一致；
    macOS 上落到 ~/Library/Preferences/e0e1/e0e1-wx-plugins。取不到时返回 None。
    """
    try:
        return config_dir()
    except RuntimeError:
        return None


def default_config_path() -> Path:
    return config_dir() / CONFIG_FILE_NAME


def lock_path(config_path: Path) -> Path:
    """单实例锁与配置同目录：换配置目录就等于换一个实例。"""
    return Path(config_path).with_name(LOCK_FILE_NAME)


def program_dir() -> Path | None:
    """打包后 exe 所在目录；源码运行返回 None。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return None


def log_path(config_path: Path) -> Path:
    """日志位置：打包后放程序所在目录，玩家报错时直接把日志发过来。

    源码运行仍放配置目录，避免往仓库里丢文件。
    """
    program = program_dir()
    if program is not None and sys.platform == "darwin":
        # .app 包内部不该写文件（会破坏签名），Mac 打包版日志放 ~/Library/Logs。
        return Path.home() / "Library" / "Logs" / "e0e1-wx-plugins" / LOG_FILE_NAME
    if program is not None:
        return program / LOG_FILE_NAME
    return Path(config_path).parent / "logs" / LOG_FILE_NAME
