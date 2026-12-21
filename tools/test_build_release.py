"""打包命令：两种模式都带连接脚本，都不带 gRPC；release 把白名单编进 exe。"""
from pathlib import Path
import importlib.util

spec=importlib.util.spec_from_file_location('build_release_test',Path(__file__).with_name('build_exe.py'))
build=importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

KWARGS=dict(windowed=True,onefile=False,exclude_frida=False,keep_cryptography=False,features_file=None,build_file=Path('build.json'))


def test_connection_scripts_are_included_in_both_build_modes():
    scripts = list((build.ROOT / 'package/plugin_manager').glob('*.js'))
    assert scripts
    for release in (True, False):
        command = build.build_command(**KWARGS, release=release)
        resources = [command[i + 1] for i, arg in enumerate(command) if arg == '--add-data']
        for script in scripts:
            assert any(Path(item.split(';')[0]) == script for item in resources), script.name


def test_no_build_mode_ships_grpc_or_certs():
    for release in (True, False):
        command = build.build_command(**KWARGS, release=release)
        collected = [command[i+1] for i, value in enumerate(command) if value == '--collect-all']
        assert 'grpc' not in collected
        assert collected == ['certifi']
        assert command[command.index('grpc')-1] == '--exclude-module'
        assert not any('certs' in item or 'grpc_stub' in item for item in command)


def test_release_embeds_whitelist_and_debug_keeps_debug_modules():
    release = build.build_command(**KWARGS, release=True)
    assert 'package.plugin_manager.whitelist_data' in release
    assert release[release.index('package.plugin_manager.wechat_debug_export')-1] == '--exclude-module'
    debug = build.build_command(**KWARGS, release=False)
    assert 'package.plugin_manager.whitelist_data' not in debug
    assert 'package.plugin_manager.wechat_debug_export' not in debug


def test_whitelist_module_is_generated_from_players_json(tmp_path):
    players = tmp_path / 'players.json'
    players.write_text('{"players": [{"id": "2", "remark": "x"}, "1"]}', encoding='utf-8')
    target = tmp_path / 'whitelist_data.py'
    assert build.write_whitelist_module(players, target) == 2
    namespace = {}
    exec(target.read_text(encoding='utf-8'), namespace)
    assert namespace['PLAYER_IDS'] == frozenset({'1', '2'})
    assert 'remark' not in target.read_text(encoding='utf-8')


def test_every_lazy_runtime_script_is_bundled():
    """lazy_runtime 运行时按文件读取的脚本，漏打包会在初始化时报 No such file。"""
    import sys
    if str(build.ROOT) not in sys.path:
        sys.path.insert(0, str(build.ROOT))
    from package.plugin_manager.lazy_runtime import SOURCES
    for release in (True, False):
        command = build.build_command(**KWARGS, release=release)
        resources = {Path(command[i + 1].split(';')[0]) for i, arg in enumerate(command) if arg == '--add-data'}
        for files in SOURCES.values():
            for folder, name in files:
                assert build.ROOT / 'package' / folder / name in resources, name


def test_unused_heavy_modules_are_excluded():
    """cv2、语音库、MCP 服务端栈都不在插件运行路径上，两种模式都不打包。"""
    for release in (True, False):
        command = build.build_command(**KWARGS, release=release)
        excluded = {command[i + 1] for i, arg in enumerate(command) if arg == '--exclude-module'}
        assert {'cv2', 'sounddevice', 'miniaudio', 'edge_tts', 'av', 'mcp', 'uvicorn', 'pydantic', 'pygments'} <= excluded
        assert not any('voice_windows.ps1' in item for item in command)


def test_plugin_runtime_never_imports_excluded_modules():
    """导入插件管理器全部模块后，被排除的库一个都不应被加载。"""
    import subprocess, sys
    code = (
        "import sys,pkgutil,importlib;sys.path.insert(0,'.');import plugin_main\n"
        "for pkg in ('package.plugin_manager','package.daily_tasks','package.runtime'):\n"
        "    p=importlib.import_module(pkg)\n"
        "    [importlib.import_module(m.name) for m in pkgutil.walk_packages(p.__path__,pkg+'.')]\n"
        "print(','.join(sorted({n.split('.')[0] for n in sys.modules})))"
    )
    loaded = set(subprocess.run([sys.executable, '-c', code], cwd=build.ROOT, capture_output=True, text=True,
                                env={**__import__('os').environ, 'QT_QPA_PLATFORM': 'offscreen'}, check=True).stdout.strip().split(','))
    # httpx 导入时会试着加载命令行客户端用的 click/pygments，缺了会自己兜底
    optional = {'click', 'pygments', 'rich'}
    hit = {name for name in build.EXCLUDED_MODULES if '.' not in name and name in loaded} - optional
    assert not hit, hit


def test_httpx_works_without_its_cli_dependencies():
    import subprocess, sys
    code = ("import sys\nfor m in ('click','pygments','rich'): sys.modules[m]=None\n"
            "import httpx;httpx.Client(trust_env=False).close()")
    subprocess.run([sys.executable, '-c', code], check=True)


def test_build_info_records_build_time_and_commit(tmp_path, monkeypatch):
    import build_exe
    from package.plugin_manager import build_info
    monkeypatch.setattr(build_exe, 'BUILD_DIR', tmp_path)
    monkeypatch.setattr(build_exe, 'git_commit', lambda: 'abc1234+dirty')
    path = build_exe.write_build_info(mode='release', version='1.5.2')
    monkeypatch.setattr(build_info, 'build_file_path', lambda: path)
    info = build_info.load()
    assert (info.mode, info.version, info.commit) == ('release', '1.5.2', 'abc1234+dirty')
    assert len(info.built) == 19
