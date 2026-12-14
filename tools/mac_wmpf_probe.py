"""macOS 微信小程序运行时（WMPF）环境探针：为逆向 Mac 版偏移收集第一手信息。

这个脚本只负责"看"：系统版本、CPU 架构、SIP 状态、微信与 WeChatAppEx 的版本、
进程树、签名权限，以及（加 --attach 时）Frida 能否附加并列出主框架模块的基址和路径。
它不挂任何钩子、不改内存、不碰游戏；附加后立刻 detach。

用法（在 Mac 上、仓库根目录）：
    python3 tools/mac_wmpf_probe.py                # 只看进程和版本，不需要 Frida 权限
    python3 tools/mac_wmpf_probe.py --attach       # 额外测试 Frida 附加（需先在微信里打开一次小程序）
    python3 tools/mac_wmpf_probe.py --out probe.json

把输出的 JSON 发回来即可，里面只有路径、版本和模块信息，没有账号数据。
"""
from __future__ import annotations

import argparse
import json
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

WECHAT_APP = Path("/Applications/WeChat.app")
# 主框架可能的模块名：微信 3.x 是 "WeChatAppEx Framework"，4.x 未实测，按关键字列出所有候选。
MODULE_KEYWORDS = ("wechatappex", "flue", "wmpf", "radium", "xweb", "framework")


def run(command: list[str]) -> str:
    """跑一个只读系统命令，失败时把错误当文本返回（探针不因单项失败中断）。"""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=20)
        return done.stdout.strip() or done.stderr.strip()
    except Exception as exc:  # noqa: BLE001 - 探针要尽量收集
        return f"<失败：{exc}>"


def read_plist(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            info = plistlib.load(handle)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    keys = ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion", "CFBundleExecutable")
    return {key: info.get(key) for key in keys}


def bundles() -> dict:
    """列出 WeChat.app 下所有 .app / .framework 的版本，用来定位 WMPF 所在位置与版本号。"""
    result = {"WeChat.app": read_plist(WECHAT_APP / "Contents" / "Info.plist")}
    if not WECHAT_APP.exists():
        result["error"] = "未找到 /Applications/WeChat.app"
        return result
    for plist in sorted(WECHAT_APP.glob("Contents/**/Info.plist")):
        text = str(plist)
        if any(word in text.casefold() for word in ("wechatappex", "wmpf", "radium", "flue", "xweb")):
            result[str(plist.relative_to(WECHAT_APP))] = read_plist(plist)
    return result


def processes() -> list[dict]:
    """WeChat 相关进程（名字/路径/父进程），不依赖 Frida。"""
    output = run(["ps", "-axo", "pid=,ppid=,comm="])
    found = []
    for line in output.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and "wechat" in parts[2].casefold():
            found.append({"pid": int(parts[0]), "ppid": int(parts[1]), "path": parts[2]})
    return found


def attach_probe(pids: list[int]) -> list[dict]:
    """逐个尝试 Frida 附加并列出候选模块；只读，附加后立即 detach。"""
    try:
        import frida
    except ImportError:
        return [{"error": "未安装 frida（pip install frida==17.9.1）"}]
    results = []
    device = frida.get_local_device()
    for pid in pids:
        entry = {"pid": pid}
        try:
            session = device.attach(pid)
        except Exception as exc:  # noqa: BLE001 - SIP/签名拦截时这里会报错，正是要收集的信息
            entry["attach_error"] = str(exc)
            results.append(entry)
            continue
        try:
            script = session.create_script("""
                send(Process.enumerateModules()
                    .map(m => ({name: m.name, base: m.base.toString(), size: m.size, path: m.path})));
            """)
            modules = []
            script.on("message", lambda message, _data: modules.extend(message.get("payload") or []))
            script.load()
            entry["modules"] = [module for module in modules
                                if any(word in module["name"].casefold() for word in MODULE_KEYWORDS)]
            entry["module_count"] = len(modules)
            script.unload()
        except Exception as exc:  # noqa: BLE001
            entry["script_error"] = str(exc)
        finally:
            session.detach()
        results.append(entry)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="macOS 微信 WMPF 环境探针（只读）")
    parser.add_argument("--attach", action="store_true", help="额外测试 Frida 附加并列出模块")
    parser.add_argument("--out", type=Path, help="把结果写到 JSON 文件")
    args = parser.parse_args()
    if sys.platform != "darwin":
        print("这个探针只在 macOS 上有意义", file=sys.stderr)
        return 2

    procs = processes()
    report = {
        "macos": platform.mac_ver()[0],
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "sip": run(["csrutil", "status"]),
        "bundles": bundles(),
        "processes": procs,
        "wechatappex_entitlements": run(["codesign", "-d", "--entitlements", "-", "--xml",
                                         str(WECHAT_APP / "Contents" / "MacOS" / "WeChatAppEx.app")]),
        "wechat_signature": run(["codesign", "-dv", str(WECHAT_APP)]),
    }
    if args.attach:
        pids = [proc["pid"] for proc in procs if "wechatappex" in proc["path"].casefold()]
        report["attach"] = attach_probe(pids[:4]) if pids else [{"error": "没有 WeChatAppEx 进程，先打开一次小程序"}]
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
