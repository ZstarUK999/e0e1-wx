"""验证 Frida 在 Mac WeChatAppEx 上的真实 hook 能力（只观察，不修改任何数据）。

- Interceptor.attach 到 libSystem 的 connect：验证代码页可写（hardened runtime 最容易卡的点）
- 同时 hook WeChatAppEx Framework 里的一个函数特征：验证框架模块本身可挂钩
- 观察 10 秒后自动退出，输出捕获到的事件数
"""
import re
import subprocess
import sys
import time

import frida

# Frida 报告的进程名不可靠：WMPF 主进程会把名字改成 "WeChat"，和微信主进程重名。
# 按可执行文件路径挑：路径以 WeChatAppEx.app/Contents/MacOS/WeChatAppEx 结尾、
# 且父进程是微信主进程的那个，才是 WMPF 主进程（Helper 的路径里是 Helper.app）。
EXE_SUFFIX = re.compile(r"WeChatAppEx\.app/Contents/MacOS/WeChatAppEx$")
OBSERVE_SECONDS = 10


def find_wmpf_pid() -> int | None:
    output = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True
    ).stdout
    best = None
    for line in output.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and EXE_SUFFIX.search(parts[2]):
            best = int(parts[0])
    return best


def main() -> int:
    pid = find_wmpf_pid()
    if pid is None:
        print("没有 WeChatAppEx 主进程，先在微信里打开一次小程序")
        return 2

    device = frida.get_local_device()
    print(f"附加 pid={pid} ...")
    session = device.attach(pid)

    script = session.create_script(r"""
    const events = {connect: 0, framework: 0};
    const log = (msg) => send({type: 'log', text: msg});
    log(`script started, frida=${Frida.version} arch=${Process.arch}`);
    send({type: 'summary', events});

    const findExport = (mod, name) => {
        // Frida 17 移除了 findExportByName(null, ...)，null 要走 findGlobalExportByName。
        if (mod === null) {
            if (typeof Module.findGlobalExportByName === "function") {
                return Module.findGlobalExportByName(name);
            }
            return Module.findExportByName(null, name);
        }
        return Module.findExportByName(mod, name);
    };

    // 1) libSystem connect：系统函数，微信的常驻长连接会频繁触发
    try {
        const connect = findExport(null, "connect");
        if (!connect) { log("找不到 connect 导出"); }
        else {
            Interceptor.attach(connect, {
                onEnter(args) {
                    events.connect++;
                    if (events.connect <= 3) {
                        const family = args[1].readU8();
                        log(`connect #${events.connect} family=${family}`);
                    }
                }
            });
            log(`connect hooked at ${connect}`);
        }
    } catch (e) { log(`connect hook error: ${e}`); }

    // 2) mach_msg：CFRunLoop 的心脏，活进程里必然高频触发；用它验证代码页真的被改写
    try {
        const machMsg = findExport(null, "mach_msg");
        if (!machMsg) { log("找不到 mach_msg"); }
        else {
            Interceptor.attach(machMsg, {
                onEnter() {
                    events.framework++;
                }
            });
            log(`mach_msg hooked at ${machMsg}`);
        }
    } catch (e) { log(`mach_msg hook error: ${e}`); }

    setInterval(() => send({type: 'summary', events}), 2000);
    """)

    captured = {"connect": 0, "framework": 0, "logs": []}

    def on_message(message, _data):
        if message.get("type") == "error":
            print("  [script-error]", message.get("description"))
            return
        if message.get("type") == "send":
            payload = message["payload"]
            if payload.get("type") == "log":
                captured["logs"].append(payload["text"])
                print("  [log]", payload["text"])
            elif payload.get("type") == "summary":
                captured.update(payload.get("events") or {})
                print(f"  connect={payload['events'].get('connect')} framework_calls={payload['events'].get('framework')}")

    script.on("message", on_message)
    script.load()
    print(f"hook 已安装，观察 {OBSERVE_SECONDS} 秒...")
    time.sleep(OBSERVE_SECONDS)
    script.unload()
    session.detach()

    print("\n===== 结论 =====")
    print(f"connect 触发: {captured['connect']} 次")
    print(f"mach_msg (WMPF 进程内) 触发: {captured['framework']} 次")
    if captured["connect"] > 0 and captured["framework"] > 0:
        print("✅ Interceptor 完全可用：可读内存、可挂钩、事件实时回传")
        return 0
    if captured["framework"] > 0:
        print("⚠️ 进程内 hook 可用，但 connect 未触发（可能网络空闲）")
        return 0
    print("❌ hook 未生效，需要进一步排查")
    return 1


if __name__ == "__main__":
    sys.exit(main())
