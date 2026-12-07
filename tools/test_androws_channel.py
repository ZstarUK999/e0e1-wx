import asyncio
import hashlib
import json
import logging
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from package.devtools import androws
from package.devtools.bridge import RealDebugEngineBridge
from package.plugin_manager.androws import AndrowsTransport


def process(pid, ppid, path):
    return SimpleNamespace(pid=pid, name='WeChatAppEx.exe', parameters={'ppid':ppid, 'path':path})


def test_find_runtime_excludes_wechat_and_infers_inaccessible_main(monkeypatch):
    monkeypatch.setattr(androws.psutil, 'Process', lambda pid: SimpleNamespace(name=lambda:'WeChatAppEx.exe'))
    selected, dll = androws.find_runtime([
        process(1,10,r'C:\WeChat\RadiumWMPF\25799\WeChatAppEx.exe'),
        process(2,20,r'C:\Tencent\Androws\WmpfRuntime\5.10.7300.414\runtime\WeChatAppEx.exe'),
        process(3,20,r'C:\Tencent\Androws\WmpfRuntime\5.10.7300.414\runtime\WeChatAppEx.exe'),
    ])
    assert selected == 20
    assert dll.name == 'flue.dll'


def test_ambiguous_instances_are_rejected(monkeypatch):
    monkeypatch.setattr(androws.psutil, 'Process', lambda pid: SimpleNamespace(name=lambda:'WeChatAppEx.exe'))
    with pytest.raises(RuntimeError, match='唯一'):
        androws.find_runtime([process(i,i+20,r'C:\Tencent\Androws\WmpfRuntime\v\WeChatAppEx.exe') for i in (1,2)])


def test_unknown_or_mismatched_binary_never_uses_wechat_profile(tmp_path):
    dll=tmp_path/'flue.dll'; dll.write_bytes(b'unknown')
    with pytest.raises(RuntimeError, match='尚未适配'):
        androws.load_profile(dll,tmp_path)
    digest=hashlib.sha256(b'unknown').hexdigest()
    (tmp_path/'androws').mkdir()
    path=tmp_path/'androws'/f'{digest}.json'
    path.write_text(json.dumps({'SHA256':'wrong','Channel':'androws'}))
    with pytest.raises(RuntimeError, match='校验失败'):
        androws.load_profile(dll,tmp_path)


def test_channel_reaches_engine_without_changing_default(monkeypatch):
    import package.devtools.bridge as bridge
    seen=[]
    class Engine:
        def __init__(self,options,logger): seen.append(options.channel); self.status={}
        def on_status_change(self,cb): pass
        async def start(self): pass
    monkeypatch.setattr(bridge,'DebugEngine',Engine)
    async def run():
        await RealDebugEngineBridge().start({'channel':'androws'},9422,63000,lambda s:None)
        await RealDebugEngineBridge().start({},9421,62000,lambda s:None)
    asyncio.run(run())
    assert seen==['androws','wechat']


def test_androws_start_waits_for_hook_before_launch(monkeypatch,caplog):
    import package.plugin_manager.androws as channel
    calls=[]
    monkeypatch.setattr(channel,'androws_ready',lambda:True)
    monkeypatch.setattr(channel,'launch_game',lambda:calls.append('launch'))
    async def ready(): calls.append('hook')
    with caplog.at_level(logging.INFO,logger='plugin_manager'):
        asyncio.run(channel.ensure_game_started(before_open=ready))
    assert calls==['hook','launch']
    assert '小游戏运行进程已匹配' in caplog.text
    assert '开始等待调试链路就绪' in caplog.text
    stages = [rec.message for rec in caplog.records if rec.message.startswith('应用宝启动链路 #')]
    assert len({line.split('：', 1)[0] for line in stages}) == 1
    assert [line.split('：', 1)[1].split('（', 1)[0] for line in stages] == [
        '启动检查开始', '检查运行进程开始', '检查运行进程完成', '等待调试链路开始',
        '等待调试链路完成', '发送游戏打开请求开始', '发送游戏打开请求完成', '启动检查完成',
    ]


def test_failed_hook_does_not_open_game(monkeypatch,caplog):
    import package.plugin_manager.androws as channel
    calls=[]
    monkeypatch.setattr(channel,'androws_ready',lambda:True)
    monkeypatch.setattr(channel,'launch_game',lambda:calls.append('launch'))
    monkeypatch.setattr(channel,'_log_wmpf_candidates',lambda:calls.append('diagnostics'))
    async def ready(): raise RuntimeError('bad fingerprint')
    with pytest.raises(RuntimeError,match='bad fingerprint'):
        asyncio.run(channel.ensure_game_started(before_open=ready))
    assert calls==['diagnostics']
    assert '等待调试链路失败' in caplog.text
    assert 'bad fingerprint' in caplog.text
    assert '启动检查失败' in caplog.text
    assert '发送游戏打开请求开始' not in caplog.text


def test_startup_logs_launcher_and_process_wait_when_runtime_is_absent(monkeypatch, caplog):
    import package.plugin_manager.androws as channel

    readiness = iter([False, True])
    opened = []
    monkeypatch.setattr(channel, 'androws_ready', lambda: next(readiness))
    monkeypatch.setattr(channel, '_log_wmpf_processes', lambda stage: None)
    monkeypatch.setattr(channel, 'launch_game', lambda: opened.append(True))

    with caplog.at_level(logging.INFO, logger='plugin_manager'):
        assert asyncio.run(channel.ensure_game_started())

    assert len(opened) == 2
    assert '首次发送打开请求完成' in caplog.text
    assert '等待运行进程完成' in caplog.text
    assert '此调用未请求调试链路' in caplog.text
    assert '等待调试链路完成' not in caplog.text


def test_androws_transport_is_separate_channel():
    assert AndrowsTransport.platform_name=='应用宝'
    assert AndrowsTransport.channel=='androws'


def test_launcher_locates_nondefault_installation_from_running_client(tmp_path,monkeypatch,caplog):
    import logging
    import winreg
    import package.plugin_manager.androws as channel

    application=tmp_path/'Tencent'/'Androws'/'Application'
    version=application/'5.10.7900.6861'
    version.mkdir(parents=True)
    launcher=application/'AndrowsLauncher.exe'
    launcher.touch()
    monkeypatch.setenv('ProgramFiles',str(tmp_path/'default'))
    def no_protocol(*args):
        raise FileNotFoundError('missing protocol')
    monkeypatch.setattr(winreg,'OpenKey',no_protocol)
    monkeypatch.setattr(channel.psutil,'process_iter',lambda _:iter([
        SimpleNamespace(info={'name':'WeChatAppEx.exe','exe':None}),
        SimpleNamespace(info={'name':'Androws.exe','exe':str(version/'Androws.exe')}),
    ]))
    with caplog.at_level(logging.INFO,logger='plugin_manager'):
        assert channel.launcher_path()==launcher
    assert '已通过运行中的客户端找到' in caplog.text


@pytest.mark.parametrize('template, expected', [
    ('--mode cafe "%1"', ['--mode', 'cafe', 'androws://test']),
    ('"--url=%L"', ['--url=androws://test']),
    ('%*', ['androws://test']),
    ('--mode cafe', ['--mode', 'cafe', 'androws://test']),
])
def test_registered_launcher_accepts_custom_exe_and_preserves_args(tmp_path, monkeypatch, template, expected):
    import winreg
    import package.plugin_manager.androws as channel

    launcher = tmp_path / '腾讯 应用宝' / 'launcher.exe'
    launcher.parent.mkdir()
    launcher.touch()
    monkeypatch.setattr(winreg, 'OpenKey', lambda *args: nullcontext())
    monkeypatch.setattr(winreg, 'QueryValueEx', lambda *args: (f'"{launcher}" {template}', winreg.REG_SZ))

    assert channel._launcher_args('androws://test') == [str(launcher), *expected]


@pytest.mark.parametrize('error, message', [
    (FileNotFoundError(), '文件不存在'),
    (PermissionError(), '访问被拒绝'),
])
def test_launcher_failure_reports_distinct_reasons(caplog, error, message):
    import logging
    import package.plugin_manager.androws as channel

    def stat():
        raise error

    with caplog.at_level(logging.INFO, logger='plugin_manager'):
        assert not channel._launcher_is_file(SimpleNamespace(stat=stat), 'androws:// 注册目标')
    assert message in caplog.text


def test_runtime_diagnostics_report_unique_unmatched_paths(monkeypatch, caplog):
    import logging
    import package.plugin_manager.androws as channel

    path = r'Z:\腾讯应用宝\runtime\WeChatAppEx.exe'
    monkeypatch.setattr(channel, '_wmpf_process_paths', lambda: iter([path, path, None]))
    monkeypatch.setattr(channel, '_registered_launch_args', lambda *args, **kwargs: None)
    with caplog.at_level(logging.INFO, logger='plugin_manager'):
        channel._log_wmpf_processes('等待超时')

    assert '路径不可读取=1，匹配应用宝路径=0' in caplog.text
    assert '显示 1/1 个' in caplog.text
    assert repr(path) in caplog.text


@pytest.mark.parametrize('root', [r'Z:\手游模拟\腾讯应用宝', r'D:\Games\Custom Store', r'\\lab\games\store'])
def test_runtime_diagnostics_identify_registered_install(monkeypatch, caplog, root):
    import logging
    import package.plugin_manager.androws as channel

    app_exe = root + r'\wmpfruntime\5.10.7300.414\runtime\WeChatAppEx.exe'
    wechat_exe = r'Z:\Dolagame\WeChat\RadiumWMPF\26295\runtime\WeChatAppEx.exe'
    unrelated = root + r'-other\WmpfRuntime\runtime\WeChatAppEx.exe'
    monkeypatch.setattr(channel, '_wmpf_process_paths', lambda: iter([app_exe, app_exe, wechat_exe, unrelated]))
    monkeypatch.setattr(channel, '_registered_launch_args', lambda *args, **kwargs: [root + r'\launcher.exe'])

    with caplog.at_level(logging.INFO, logger='plugin_manager'):
        channel._log_wmpf_processes('等待超时')

    diagnostic, = (rec.message for rec in caplog.records if '注册安装目录下的运行文件' in rec.message)
    assert '显示 1/1 个' in diagnostic
    assert repr(app_exe) in diagnostic
    assert repr(wechat_exe) not in diagnostic
    assert repr(unrelated) not in diagnostic


def test_candidate_diagnostics_report_each_pid_and_read_errors(monkeypatch, caplog):
    import logging
    import package.plugin_manager.androws as channel

    exe = r'Z:\腾讯应用宝\WmpfRuntime\runtime\WeChatAppEx.exe'
    dll = r'Z:\腾讯应用宝\WmpfRuntime\runtime\flue.dll'
    launcher = r'Z:\腾讯应用宝\launcher.exe'

    def inaccessible():
        raise channel.psutil.AccessDenied(pid=11)

    procs = [
        SimpleNamespace(pid=10, info={'exe': exe}, ppid=lambda: 8,
                        parent=lambda: SimpleNamespace(as_dict=lambda *args, **kwargs: {'exe': launcher}),
                        memory_maps=lambda: [SimpleNamespace(path=dll), SimpleNamespace(path=dll)]),
        SimpleNamespace(pid=11, info={'exe': exe}, ppid=lambda: 10,
                        parent=inaccessible, memory_maps=inaccessible),
    ]
    monkeypatch.setattr(channel, '_wmpf_processes', lambda: iter(procs))

    with caplog.at_level(logging.INFO, logger='plugin_manager'):
        channel._log_wmpf_candidates()

    first = next(rec.message for rec in caplog.records if '诊断：PID=10' in rec.message)
    second = next(rec.message for rec in caplog.records if '诊断：PID=11' in rec.message)
    assert '父PID=8' in first
    assert repr(launcher) in first
    assert first.count(repr(dll)) == 1
    assert '父PID=10' in second
    assert '父进程读取错误=AccessDenied，flue.dll状态=AccessDenied' in second
