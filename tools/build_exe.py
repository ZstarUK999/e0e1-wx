"""插件管理器打包脚本：PyInstaller 产物 + 运行时资源 + 体积报告。

默认产出 onedir 目录（不是单文件），因为后续要做文件级增量更新，单文件 exe
每次更新都要整包重下。

用法::

    python tools/build_exe.py                 # onedir + 控制台（首次打包便于看报错）
    python tools/build_exe.py --windowed      # onedir + 无控制台（正式分发）
    python tools/build_exe.py --onefile       # 单文件（仅用于对比体积）
    python tools/build_exe.py --exclude-frida # 排除 frida（默认是保留的）
    python tools/build_exe.py --features build/features.json  # 按 profile 开关功能
    python tools/build_exe.py --dry-run       # 只打印命令不执行
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "plugin_main.py"
APP_NAME = "e0e1-wx-plugins"
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"
# profile 放 tools/ 而不是 build/：build/ 是 PyInstaller 的输出目录，已被 git 忽略。
DEFAULT_FEATURES = ROOT / "tools" / "features.json"
PLAYERS_FILE = ROOT / "tools" / "config" / "players.json"
# 白名单编译产物：打包前由 players.json 生成，编进 exe（已被 git 忽略）
WHITELIST_MODULE = ROOT / "package" / "plugin_manager" / "whitelist_data.py"

MODE_RELEASE = "release"
MODE_DEBUG = "debug"

# 可以在 profile 里关掉的功能。写进产物的文件只记录被关掉的项，
# 没写到的项在运行时一律视为开启，所以老产物和源码运行不受影响。
KNOWN_TASKS: tuple[str, ...] = (
    "sanshi_tombs", "artifact_tombs", "sanshi_raid", "artifact_raid",
    "sanshi_fill", "artifact_fill", "energy", "offline_reward", "boss_daily", "pve_daily", "arena", "free_summon", "pet_hatch", "pet_fodder",
    "auction_prepare", "fengdu_auction_prepare",
)
KNOWN_PANELS: tuple[str, ...] = (
    "global", "daily", "bloodmoon", "voice", "flag_upgrade", "player", "treasure", "damage", "debug",
    "energy", "mines", "arena", "boss_daily", "pve_daily", "pet_hatch", "daily_auctions",
)

# 运行时按 __file__ 相对定位读取的资源：源码在 package/ 下，冻结后落在
# _internal/ 内，同名相对目录必须原样保留，否则会静默读不到。
RESOURCES: tuple[tuple[str, str], ...] = (
    ("package/daily_tasks/daily_runtime.js", "package/daily_tasks"),
    ("package/daily_tasks/sweep_runtime.js", "package/daily_tasks"),
    ("package/daily_tasks/routine_runtime.js", "package/daily_tasks"),
    ("package/daily_tasks/boss_training.js", "package/daily_tasks"),
    ("package/daily_tasks/boss_runtime.js", "package/daily_tasks"),
    ("package/daily_tasks/gate_drill.js", "package/daily_tasks"),
    ("package/daily_tasks/pve_daily.js", "package/daily_tasks"),
    ("package/plugin_manager/pve_hand.js", "package/plugin_manager"),
    ("package/plugin_manager/boss_timing.js", "package/plugin_manager"),
    ("package/plugin_manager/pve_ui.js", "package/plugin_manager"),
    ("package/plugin_manager/stage_strategy.js", "package/plugin_manager"),
    ("package/plugin_manager/stage_reader.js", "package/plugin_manager"),
    ("package/plugin_manager/stage_log.js", "package/plugin_manager"),
    ("package/plugin_manager/gate_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/talisman_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/pve_strategy.js", "package/plugin_manager"),
    ("package/plugin_manager/desire_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/automation_overlay.js", "package/plugin_manager"),
    ("package/plugin_manager/pve_assist_overlay.js", "package/plugin_manager"),
    ("package/plugin_manager/battle_assist_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/auction_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/legion_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/friend_simulation.js", "package/plugin_manager"),
    ("package/plugin_manager/plugin_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/exception_capture.js", "package/plugin_manager"),
    ("package/plugin_manager/legion_boss_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/season_insight_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/flag_upgrade_runtime.js", "package/plugin_manager"),
    ("package/plugin_manager/wechat_reconnect.js", "package/plugin_manager"),
    ("package/plugin_manager/startup_cleanup.js", "package/plugin_manager"),
    ("package/plugin_manager/wechat_native_controls.js", "package/plugin_manager"),
    ("package/plugin_manager/wechat_recent.ps1", "package/plugin_manager"),
    ("package/plugin_manager/wechat_images", "package/plugin_manager/wechat_images"),
    ("package/plugin_manager/douyin_images", "package/plugin_manager/douyin_images"),
    ("package/plugin_manager/douyin_bridge.js", "package/plugin_manager"),
    ("tools/config/daily_tasks.json", "tools/config"),
    ("tools/js", "tools/js"),
    ("tools/hook.js", "tools"),  # frida 注入脚本，缺失会导致调试启动失败
    ("tools/hook_androws.js", "tools"),
    ("tools/config/androws", "tools/config/androws"),
    ("tools/config/win", "tools/config/win"),  # 各 WMPF 版本偏移配置
    ("tools/config/wi32", "tools/config/wi32"),
    ("tools/wmpf_autodetect", "tools/wmpf_autodetect"),  # 无现成配置时现算偏移
)

# 明确用不到的重量级模块。frida 只在 package/devtools/engine.py 里被函数内惰性
# import，插件管理器走 CDP 不走 frida，排除后体积和杀软误报都明显下降。
# 构建完成后从 _internal 里删掉的冗余文件。PySide6 的 hook 会无条件收走整套 Qt
# DLL，光靠 --exclude-module 只去掉了 Python 绑定，DLL 还在，只能事后删。
TRIM_FILES: tuple[str, ...] = (
    "PySide6/opengl32sw.dll",  # 软件 OpenGL，20MB，Widgets 程序用不到
    "PySide6/Qt6Quick.dll",
    "PySide6/Qt6Qml.dll",
    "PySide6/Qt6QmlMeta.dll",
    "PySide6/Qt6QmlModels.dll",
    "PySide6/Qt6QmlWorkerScript.dll",
    "PySide6/Qt6Pdf.dll",
    "PySide6/Qt6VirtualKeyboard.dll",
    "PySide6/Qt6OpenGL.dll",
    "PySide6/Qt6Network.dll",
    "PySide6/Qt6Svg.dll",
    "PySide6/plugins/tls",
    "PySide6/plugins/networkinformation",
    "PySide6/translations",  # Qt 自带的多语言翻译，界面全是自写中文，用不到
    # pywin32 是被 site-packages 里的 .pth 带进来的，项目里没有任何引用
    "pythonwin",
    "win32com",
    "win32",
)

EXCLUDED_MODULES: tuple[str, ...] = (
    "cryptography",  # 插件链路只用 pycryptodome(Crypto) 与 hashlib，20MB 的 Rust 绑定用不上
    "pytest",
    "_pytest",
    "IPython",
    "numpy",
    "PIL",
    # OpenCV 112MB：只有图像识别启动/黑屏恢复用，它依赖的 numpy、PIL 本来就被排除，
    # 在包里一直加载不起来；打进去只是死重。要启用这两个功能得连 numpy/PIL 一起加回来。
    "cv2",
    # 语音辅助已关闭，这些库只在语音功能里按需导入
    "sounddevice",
    "miniaudio",
    "edge_tts",
    "av",
    # MCP 服务端（老的调试主程序才用）：插件只用到 mcp_control.cdp_client，
    # 但 PyInstaller 会顺着函数内导入把整个 MCP/ASGI 栈收进来
    "mcp",
    "uvicorn",
    "starlette",
    "pydantic",
    "pydantic_core",
    "opentelemetry",
    "jsonschema",
    "package.mcp_control.worker",
    "package.mcp_control.local_app",
    "package.mcp_control.http_entry",
    # httpx 命令行客户端的依赖；httpx 自己对缺失做了兜底
    "click",
    "pygments",
    "rich",
    "setuptools",
    "tkinter",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtWebView",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSerialPort",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSensors",
    "PySide6.QtSpatialAudio",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebSockets",
)


def git_commit() -> str:
    """当前提交的短哈希；工作区有未提交改动时加 +dirty。取不到返回空串。"""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                                text=True, timeout=10, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                               capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return commit + ("+dirty" if dirty else "")


def write_build_info(*, mode: str, version: str) -> Path:
    """把构建模式、版本、打包时间和提交写进产物；客户端靠它区分调试版和正式版，日志靠它认出是哪个包。"""
    from datetime import datetime
    target_path = BUILD_DIR / "bundle" / "build.json"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    info = {"mode": mode, "version": version, "built": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "commit": git_commit()}
    target_path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return target_path


def write_whitelist_module(players_file: Path = PLAYERS_FILE, target: Path = WHITELIST_MODULE) -> int:
    """把 players.json 转成 Python 常量模块，打包后名单在 exe 里，不以明文 JSON 分发。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from package.plugin_manager.whitelist import load_file

    ids = sorted(load_file(players_file))
    if not ids:
        raise ValueError(f"白名单为空：{players_file}")
    target.write_text(
        '"""由 tools/build_exe.py 根据 tools/config/players.json 生成，勿手改。"""\n\n'
        f"PLAYER_IDS = frozenset({ids!r})\n",
        encoding="utf-8",
    )
    return len(ids)


def load_features_profile(path: Path) -> dict[str, dict[str, bool]]:
    """读功能开关 profile；未知键只warn不报错，避免拼错静默生效。"""
    if not path.is_file():
        print(f"[warn] 功能开关文件不存在，全部功能保持开启：{path}")
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[warn] 功能开关文件无法解析（{exc}），全部功能保持开启")
        return {}
    if not isinstance(raw, dict):
        print("[warn] 功能开关文件不是对象，全部功能保持开启")
        return {}
    profile: dict[str, dict[str, bool]] = {}
    for section, known in (("tasks", KNOWN_TASKS), ("panels", KNOWN_PANELS)):
        values = raw.get(section)
        if not isinstance(values, dict):
            continue
        accepted: dict[str, bool] = {}
        for key, value in values.items():
            if key not in known:
                print(f"[warn] 未知{section}键，忽略：{key}")
                continue
            accepted[key] = bool(value)
        profile[section] = accepted
    return profile


def write_bundle_features(profile: dict[str, dict[str, bool]]) -> Path | None:
    """把"被关掉的功能"写成产物内的 features.json；没有关闭项就不写文件。"""
    payload: dict[str, dict[str, bool]] = {}
    for section, values in profile.items():
        disabled = {key: False for key, value in values.items() if not value}
        if disabled:
            payload[section] = disabled
    if not payload:
        return None
    # 文件名必须是 features.json：--add-data 的目标目录只决定放哪儿，文件名沿用源文件名。
    target = BUILD_DIR / "bundle" / "features.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[info] 关闭的功能：{json.dumps(payload, ensure_ascii=False)}")
    return target


def trim(internal_dir: Path) -> int:
    """删除 TRIM_FILES 列出的冗余文件，返回释放的字节数。"""
    freed = 0
    for relative in TRIM_FILES:
        target = internal_dir / relative
        if not target.exists():
            continue
        if target.is_dir():
            for item in target.rglob("*"):
                if item.is_file():
                    freed += item.stat().st_size
            shutil.rmtree(target)
        else:
            freed += target.stat().st_size
            target.unlink()
    return freed


def build_command(
    *,
    windowed: bool,
    onefile: bool,
    exclude_frida: bool,
    keep_cryptography: bool,
    features_file: Path | None,
    build_file: Path,
    release: bool,
) -> list[str]:
    """组装 PyInstaller 命令行。"""
    command: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir" if not onefile else "--onefile",
        "--console" if not windowed else "--windowed",
        "--noupx",  # UPX 会显著提高杀软误报率
        "--name",
        APP_NAME,
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR / "pyi"),
        "--specpath",
        str(BUILD_DIR),
    ]
    for module in EXCLUDED_MODULES:
        if module == "cryptography" and keep_cryptography:
            continue
        command += ["--exclude-module", module]
    if exclude_frida:
        command += ["--exclude-module", "frida"]
    # 插件不再连后台，gRPC 一律不打包
    command += ["--exclude-module", "grpc"]
    # httpx 默认用 certifi 的 CA 包校验证书
    command += ['--collect-all', 'certifi']
    release_build = release
    if release_build:
        command += ["--exclude-module", "package.plugin_manager.wechat_debug_export"]
        # 白名单模块是运行时才 import 的，必须显式收进去
        command += ["--hidden-import", "package.plugin_manager.whitelist_data"]
    for source, destination in RESOURCES:
        if not (ROOT / source).exists():
            print(f"[warn] 资源缺失，跳过：{source}")
            continue
        # 必须用绝对路径：--add-data 的相对源路径按 spec 文件所在目录解析，不是 cwd。
        command += ["--add-data", f"{ROOT / source};{destination}"]
    if features_file is not None:
        command += ["--add-data", f"{features_file};."]
    command += ["--add-data", f"{build_file};."]
    command.append(str(ENTRY))
    return command


def verify_release_bundle(target: Path, onefile: bool = False) -> None:
    """校验发行包：白名单已编进 exe，开发专用脚本没混进来。"""
    from PyInstaller.archive.readers import CArchiveReader
    executable = target if onefile else target / f"{APP_NAME}.exe"
    archive = CArchiveReader(str(executable))
    names = set()
    for name, entry in archive.toc.items():
        if entry[-1] == "z":
            names.update(archive.open_embedded_archive(name).toc)
    if "package.plugin_manager.whitelist_data" not in names:
        raise RuntimeError("发行包缺少白名单模块，请完整重建，不能使用 --skip-build")


def ensure_pyinstaller() -> None:
    """缺少 PyInstaller 时自动安装到当前解释器。"""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("[info] 安装 PyInstaller ...")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "pyinstaller"], check=True
        )


def directory_size(path: Path) -> tuple[int, int]:
    """返回目录下文件总数与总字节数。"""
    total, count = 0, 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
                count += 1
            except OSError:
                continue
    return count, total


def sync_bundle_files(
    target: Path,
    *,
    build_file: Path,
    features_file: Path | None,
    onefile: bool,
) -> None:
    """把构建信息／功能开关放进产物。

    PyInstaller 跑的时候靠 --add-data 带进去；--skip-build 没人做这件事，
    所以改了 --version 或 --features 必须自己同步一次，否则产物里还是旧的。
    白名单编在 exe 里，改了名单必须完整重建。
    """
    if onefile:
        print("[warn] 单文件模式不支持 --skip-build 同步，请完整重新构建")
        return
    internal = target / "_internal"
    if not internal.is_dir():
        print(f"[warn] 产物目录异常，跳过同步：{internal}")
        return
    shutil.copy2(build_file, internal / build_file.name)
    if features_file is not None:
        shutil.copy2(features_file, internal / features_file.name)
    print(f"[info] 已同步 build.json/features.json 到 {internal}")


def package(target: Path, version: str, onefile: bool, *, mode: str = MODE_RELEASE) -> Path:
    """按构建模式命名分发 ZIP。"""
    archive_path = DIST_DIR / f"{APP_NAME}-{version}-{mode}.zip"
    if archive_path.exists():
        archive_path.unlink()
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        if onefile:
            archive.write(target, target.name)
            return archive_path
        for path in target.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(target.parent).as_posix())
    return archive_path


def report(target: Path) -> None:
    """打印产物体积概览与最大的前 15 个文件。"""
    if not target.exists():
        print(f"[error] 产物不存在：{target}")
        return
    if target.is_file():
        size = target.stat().st_size
        print(f"\n产物：{target}  {size / 1024 / 1024:.1f} MB")
        return
    count, total = directory_size(target)
    print(f"\n产物目录：{target}")
    print(f"文件数：{count}  总大小：{total / 1024 / 1024:.1f} MB")
    largest = sorted(
        (p for p in target.rglob("*") if p.is_file()),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )[:15]
    for item in largest:
        print(f"  {item.stat().st_size / 1024 / 1024:8.1f} MB  {item.relative_to(target)}")


def main() -> int:
    global BUILD_DIR, DIST_DIR

    parser = argparse.ArgumentParser(description="打包插件管理器为 Windows 可执行文件")
    parser.add_argument("--windowed", action="store_true", help="不显示控制台窗口")
    parser.add_argument(
        "--console",
        action="store_true",
        help="显示控制台窗口（release 默认不带，加这个可以带，便于看报错）",
    )
    parser.add_argument("--onefile", action="store_true", help="产出单文件 exe（体积对比用）")
    parser.add_argument(
        "--exclude-frida",
        action="store_true",
        help="排除 frida（默认保留：调试链路靠它 hook 小程序运行时，排除后无法启动调试）",
    )
    parser.add_argument(
        "--keep-cryptography", action="store_true", help="保留 cryptography（默认排除）"
    )
    parser.add_argument(
        "--features",
        default=str(DEFAULT_FEATURES),
        help=f"功能开关 profile（默认 {DEFAULT_FEATURES}）；关掉的任务不进默认配置、不注册调度、不显示",
    )
    parser.add_argument(
        "--mode",
        choices=(MODE_DEBUG, MODE_RELEASE),
        default=MODE_DEBUG,
        help="debug：不做白名单校验、带调试功能；release：按 tools/config/players.json 白名单放行（默认 debug）",
    )
    parser.add_argument("--version", default="0.0.0-dev", help="构建版本号，写进产物的 build.json")
    parser.add_argument("--package", action="store_true", help="额外产出分发用的 zip")
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="跳过 PyInstaller，直接拿现有 dist 产物封装（改了白名单不能用，必须完整重建）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印命令不执行")
    parser.add_argument("--output-root", type=Path, help="在指定目录下写入独立的 build/ 和 dist/")
    args = parser.parse_args()

    if args.output_root is not None:
        output_root = args.output_root.resolve()
        BUILD_DIR = output_root / "build"
        DIST_DIR = output_root / "dist"

    if not ENTRY.exists():
        print(f"[error] 入口不存在：{ENTRY}")
        return 1
    release = args.mode == MODE_RELEASE
    if release and args.skip_build:
        print("[warn] --skip-build 不会更新 exe 里的白名单；改过 players.json 请完整重建")
    if release and not args.skip_build:
        try:
            count = write_whitelist_module()
        except (OSError, ValueError) as exc:
            print(f"[error] 白名单无法生成：{exc}")
            return 1
        print(f"[info] 白名单 {count} 人，已编入：{WHITELIST_MODULE.name}")

    features_file = write_bundle_features(load_features_profile(Path(args.features)))
    build_file = write_build_info(mode=args.mode, version=args.version)
    command = build_command(
        # release 默认不带控制台（玩家看到黑框会以为出错了），调试版默认带
        windowed=args.windowed or (release and not args.console),
        onefile=args.onefile,
        exclude_frida=args.exclude_frida,
        keep_cryptography=args.keep_cryptography,
        features_file=features_file,
        build_file=build_file,
        release=release,
    )
    target = DIST_DIR / APP_NAME if not args.onefile else DIST_DIR / f"{APP_NAME}.exe"
    if args.skip_build:
        if not target.exists():
            print(f"[error] 没有可复用的产物：{target}")
            return 1
        print(f"[info] 跳过构建，复用现有产物：{target}")
        sync_bundle_files(
            target,
            build_file=build_file,
            features_file=features_file,
            onefile=args.onefile,
        )
    else:
        print("命令：\n  " + " ".join(command))
        if args.dry_run:
            return 0
        ensure_pyinstaller()
        result = subprocess.run(command, cwd=str(ROOT))
        if result.returncode != 0:
            print(f"[error] PyInstaller 失败，退出码 {result.returncode}")
            return result.returncode
        if not args.onefile:
            freed = trim(target / "_internal")
            print(f"裁剪冗余：释放 {freed / 1024 / 1024:.1f} MB")
        report(target)

    if release:
        try:
            verify_release_bundle(target, args.onefile)
        except Exception as exc:
            print(f"[error] 发行包检查失败：{exc}")
            return 1

    if args.package:
        archive = package(target, args.version, args.onefile, mode=args.mode)
        print(f"[info] ZIP：{archive}")
    print("\n提示：先用 --console 版本跑一次冒烟，确认资源读取正常再出 --windowed。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
