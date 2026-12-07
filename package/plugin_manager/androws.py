"""应用宝渠道：复用 CDP 游戏传输，独立发现、启动与调试端口。"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import stat
import subprocess
import time
from contextlib import contextmanager
from itertools import count
from pathlib import Path, PureWindowsPath

import psutil

from package.devtools.androws import is_androws_path
from .transport import PluginTransport, TARGET_APPID

LOG=logging.getLogger('plugin_manager')
_URI_PLACEHOLDER = re.compile(r'%[1l*](?![a-z0-9_])', re.IGNORECASE)
_STARTUP_ATTEMPTS = count(1)


class AndrowsTransport(PluginTransport):
    platform_name = '应用宝'
    channel = 'androws'


def _wmpf_processes():
    for proc in psutil.process_iter(['name', 'exe']):
        if str(proc.info.get('name') or '').casefold()=='wechatappex.exe':
            yield proc


def _wmpf_process_paths():
    return (proc.info.get('exe') for proc in _wmpf_processes())


def androws_ready():
    return any(is_androws_path(path) for path in _wmpf_process_paths())


def _running_launcher():
    for proc in psutil.process_iter(['name', 'exe']):
        name=str(proc.info.get('name') or '').casefold()
        exe=proc.info.get('exe')
        if name not in {'androws.exe','androwslauncher.exe'} or not exe:
            continue
        path=Path(exe)
        if path.name.casefold()!=name:
            continue
        directory=path.parent
        if directory.parent.name.casefold()=='application':
            directory=directory.parent
        if directory.name.casefold()=='application' and directory.parent.name.casefold()=='androws':
            launcher=directory/'AndrowsLauncher.exe'
            if launcher.is_file():
                return launcher
    return None


def _registered_launch_args(uri, *, log_success=True):
    import ctypes
    from ctypes import wintypes
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'androws\shell\open\command') as key:
            command, kind = winreg.QueryValueEx(key, '')
        if kind == winreg.REG_EXPAND_SZ:
            command = winreg.ExpandEnvironmentStrings(command)
    except OSError as exc:
        LOG.info('应用宝启动器：无法读取 androws:// 注册，错误=%s', exc)
        return None

    if not isinstance(command, str) or not command.strip() or '\0' in command:
        LOG.info('应用宝启动器：androws:// 注册命令为空或无效')
        return None

    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    argv = shell.CommandLineToArgvW(command.lstrip(), ctypes.byref(count))
    if not argv:
        LOG.info('应用宝启动器：无法解析 androws:// 注册命令，错误码=%s', ctypes.get_last_error())
        return None
    try:
        executable, *arguments = argv[:count.value]
    finally:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(argv)

    path = Path(executable)
    if not path.is_absolute() or path.suffix.casefold() != '.exe':
        LOG.info('应用宝启动器：androws:// 注册目标不是绝对 EXE 路径：%s', path)
        return None
    if not _launcher_is_file(path, 'androws:// 注册目标'):
        return None

    expanded = [_URI_PLACEHOLDER.subn(lambda _: uri, arg) for arg in arguments]
    launch_args = [str(path), *(arg for arg, _ in expanded)]
    if not any(count for _, count in expanded):
        launch_args.append(uri)
    if log_success:
        LOG.info('应用宝启动器：已通过 androws:// 注册找到 %s', path)
    return launch_args


def _launcher_is_file(path, source):
    try:
        if stat.S_ISREG(path.stat().st_mode):
            return True
    except FileNotFoundError:
        LOG.info('应用宝启动器：%s文件不存在：%s', source, path)
    except PermissionError as exc:
        LOG.info('应用宝启动器：%s访问被拒绝：%s，错误=%s', source, path, exc)
    except OSError as exc:
        LOG.info('应用宝启动器：无法检查%s：%s，错误=%s', source, path, exc)
    else:
        LOG.info('应用宝启动器：%s不是普通文件：%s', source, path)
    return False


def _launcher_args(uri):
    registered = _registered_launch_args(uri)
    if registered is not None:
        return registered
    running=_running_launcher()
    if running is not None:
        LOG.info('应用宝启动器：已通过运行中的客户端找到 %s',running)
        return [str(running), uri]
    LOG.info('应用宝启动器：未从运行中的客户端定位到启动器，检查默认安装目录')
    path = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Tencent/Androws/Application/AndrowsLauncher.exe'
    if not _launcher_is_file(path, '默认安装目录中的启动器'):
        raise RuntimeError('找不到可访问的应用宝启动器，请检查 androws:// 注册和应用宝安装目录')
    LOG.info('应用宝启动器：已通过默认安装目录找到 %s',path)
    return [str(path), uri]


def launcher_path():
    return Path(_launcher_args('androws://')[0])


def launch_game():
    uri = f'androws://client/launchWithShortcut?pkgname={TARGET_APPID}&gameType=2&tray=1&silent=0'
    args = _launcher_args(uri)
    try:
        process = subprocess.Popen(args, executable=args[0], creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as exc:
        LOG.warning('应用宝启动器：启动失败：%s，错误=%s', args[0], exc)
        raise RuntimeError(f'无法启动应用宝启动器：{args[0]}（{exc}）') from exc
    LOG.info('应用宝启动器：已发出《遗弃之地》打开请求，启动器 PID=%s',process.pid)


def _paths_under_registered_runtime(paths):
    registered = _registered_launch_args('androws://', log_success=False)
    if registered is None:
        return []
    runtime_root = PureWindowsPath(registered[0]).parent / 'WmpfRuntime'
    matches = []
    for path in paths:
        executable = PureWindowsPath(path)
        if (executable.name.casefold() == 'wechatappex.exe'
                and '..' not in executable.parts and executable.is_relative_to(runtime_root)):
            matches.append(path)
    return sorted(matches)


def _log_wmpf_processes(stage):
    paths = list(_wmpf_process_paths())
    readable = {path for path in paths if path}
    matched = sum(is_androws_path(path) for path in paths)
    unmatched = sorted(path for path in readable if not is_androws_path(path))
    LOG.info('应用宝启动检查（%s）：同名 WeChatAppEx.exe=%s，路径不可读取=%s，匹配应用宝路径=%s',
             stage, len(paths), sum(not path for path in paths), matched)
    registered_matches = _paths_under_registered_runtime(readable) if readable else []
    if registered_matches:
        LOG.info('应用宝启动诊断（%s）：注册安装目录下的运行文件（显示 %s/%s 个）：%s',
                 stage, min(len(registered_matches), 6), len(registered_matches), registered_matches[:6])
    if unmatched:
        LOG.info('应用宝启动检查（%s）：未匹配的可执行文件路径（显示 %s/%s 个）：%s',
                 stage, min(len(unmatched), 6), len(unmatched), unmatched[:6])


def _log_wmpf_candidates():
    count = 0
    for proc in _wmpf_processes():
        count += 1
        parent_pid = parent_image = parent_error = None
        try:
            parent_pid = proc.ppid()
            parent = proc.parent()
            if parent is not None:
                parent_image = parent.as_dict(['name', 'exe'], ad_value=None)
        except psutil.Error as exc:
            parent_error = type(exc).__name__

        try:
            libraries = sorted({mapping.path for mapping in proc.memory_maps()
                                if PureWindowsPath(mapping.path).name.casefold() == 'flue.dll'})
            library_status = '已加载' if libraries else '未发现'
        except (psutil.Error, NotImplementedError) as exc:
            libraries = []
            library_status = type(exc).__name__

        LOG.info('应用宝候选进程诊断：PID=%s，EXE=%r，父PID=%s，父进程=%r，父进程读取错误=%s，flue.dll状态=%s，路径=%r',
                 proc.pid, proc.info.get('exe'), parent_pid, parent_image, parent_error, library_status, libraries)
    LOG.info('应用宝候选进程诊断：共检查 %s 个同名进程', count)


@contextmanager
def _startup_stage(attempt, stage):
    started = time.monotonic()
    LOG.info('应用宝启动链路 #%d：%s开始', attempt, stage)
    try:
        yield
    except asyncio.CancelledError:
        LOG.info('应用宝启动链路 #%d：%s已取消（%.3f 秒）', attempt, stage, time.monotonic() - started)
        raise
    except Exception as exc:
        LOG.warning('应用宝启动链路 #%d：%s失败（%.3f 秒）：%s', attempt, stage, time.monotonic() - started, exc)
        raise
    else:
        LOG.info('应用宝启动链路 #%d：%s完成（%.3f 秒）', attempt, stage, time.monotonic() - started)


async def ensure_game_started(*, before_open=None):
    # A running WMPF process alone is not evidence of a running game. Install
    # hooks first, then invoke the exact app's official entry once.
    attempt = next(_STARTUP_ATTEMPTS)
    with _startup_stage(attempt, '启动检查'):
        with _startup_stage(attempt, '检查运行进程'):
            runtime_ready = await asyncio.to_thread(androws_ready)
            LOG.info('应用宝启动检查：小游戏运行进程%s', '已匹配' if runtime_ready else '尚未匹配')
            if not runtime_ready:
                await asyncio.to_thread(_log_wmpf_processes, '启动前')
        if not runtime_ready:
            with _startup_stage(attempt, '首次发送打开请求'):
                await asyncio.to_thread(launch_game)
            with _startup_stage(attempt, '等待运行进程'):
                for _ in range(40):
                    await asyncio.sleep(.25)
                    if await asyncio.to_thread(androws_ready):
                        LOG.info('应用宝启动检查：已匹配新启动的小游戏运行进程')
                        break
                else:
                    await asyncio.to_thread(_log_wmpf_processes, '等待超时')
                    raise RuntimeError('等待应用宝小游戏进程匹配超时，请查看日志中的进程路径检查结果')
        if before_open:
            try:
                with _startup_stage(attempt, '等待调试链路'):
                    LOG.info('应用宝启动检查：开始等待调试链路就绪')
                    await before_open()
                    LOG.info('应用宝启动检查：调试链路已就绪')
            except Exception:
                try:
                    await asyncio.to_thread(_log_wmpf_candidates)
                except Exception:
                    LOG.exception('应用宝候选进程诊断失败')
                raise
        else:
            LOG.info('应用宝启动链路 #%d：此调用未请求调试链路', attempt)
        with _startup_stage(attempt, '发送游戏打开请求'):
            await asyncio.to_thread(launch_game)
    return True
