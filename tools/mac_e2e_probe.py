"""macOS 端到端探针：注入 hook.js，等待小程序打开后 9421 端口起来，并列出 CDP targets。

前置：
  1. 微信在运行，且打开过一次小程序（让 WeChatAppEx 主进程存在）
  2. tools/config/mac/addresses.<版本>.json 已存在（没有的话先跑
     `python3 tools/mac_wmpf_probe.py --attach` 或直接用引擎的自动检测）

用法（仓库根目录）：
    python3 tools/mac_e2e_probe.py --wait 120
脚本注入后会打印提示，这时去微信里打开任意小程序；端口起来后会尝试读
http://127.0.0.1:9421/json 列出 targets。
"""
from __future__ import annotations

import argparse
import json
import plistlib
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXE_PATTERN = re.compile(r"WeChatAppEx\.app/Contents/MacOS/WeChatAppEx$")


def wmpf_pid() -> int | None:
    output = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True).stdout
    found = None
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and EXE_PATTERN.search(parts[1]):
            found = int(parts[0])
    return found


def wmpf_version(pid: int) -> int:
    """按可执行文件路径推断 bundle，读 CFBundleVersion。"""
    output = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout
    path = Path(output.strip())
    for parent in path.parents:
        if parent.suffix == ".app" and parent.name.startswith("WeChatAppEx"):
            with (parent / "Contents" / "Info.plist").open("rb") as handle:
                info = plistlib.load(handle)
            text = str(info.get("CFBundleVersion") or "")
            parts = [int(p) for p in re.findall(r"\d+", text)]
            return next((p for p in parts if p >= 10000), 0)
    return 0


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def cdp_targets(port: int) -> list | str:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        return f"<失败：{exc}>"


def main() -> int:
    parser = argparse.ArgumentParser(description="macOS 微信 WMPF 端到端探针")
    parser.add_argument("--wait", type=int, default=90, help="注入后等待端口的秒数")
    parser.add_argument("--port", type=int, default=9421)
    args = parser.parse_args()
    if sys.platform != "darwin":
        print("这个探针只在 macOS 上有意义", file=sys.stderr)
        return 2

    pid = wmpf_pid()
    if pid is None:
        print("没有 WeChatAppEx 主进程：先在微信里打开一次小程序", file=sys.stderr)
        return 2
    version = wmpf_version(pid)
    config_path = ROOT / "tools" / "config" / "mac" / f"addresses.{version}.json"
    if not config_path.exists():
        print(f"缺少偏移配置 {config_path}；先跑一次引擎的自动检测，或参考 docs/mac-port.md", file=sys.stderr)
        return 2

    import frida

    config = json.dumps(json.loads(config_path.read_text(encoding="utf-8")), ensure_ascii=False)
    script_source = (ROOT / "tools" / "hook.js").read_text(encoding="utf-8").replace("@@CONFIG@@", config)

    print(f"附加 pid={pid} version={version}")
    session = frida.get_local_device().attach(pid)
    script = session.create_script(script_source)
    messages: list[str] = []

    def on_message(message, _data):
        if message.get("type") == "error":
            messages.append(f"ERROR {message.get('description')}")
            return
        payload = message.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "e0e1-hook-diagnostic":
            messages.append(f"{payload.get('event')} {payload.get('message') or ''}".strip())

    script.on("message", on_message)
    script.load()
    print("hook 已安装。现在去微信里打开任意小程序，等待 9421 起来…")

    deadline = time.time() + args.wait
    while time.time() < deadline:
        if port_open(args.port):
            break
        time.sleep(1)

    print(f"\n9421 状态：{'OPEN' if port_open(args.port) else 'CLOSED'}")
    if port_open(args.port):
        print("CDP targets:", json.dumps(cdp_targets(args.port), ensure_ascii=False)[:800])
    print("hook 诊断：")
    for line in messages[-20:]:
        print("  ", line)

    try:
        script.unload()
    except Exception:  # noqa: BLE001
        pass
    session.detach()
    return 0 if port_open(args.port) else 1


if __name__ == "__main__":
    raise SystemExit(main())
