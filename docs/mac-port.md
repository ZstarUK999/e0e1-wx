# macOS 适配（插件管理器）

用户决定（2026-12-14）：先做壳，再逆向微信 Mac；打包 .app 先不管，先打通数据链路。抖音 Mac、应用宝不在本轮范围。

## 注入实测结论（2026-12-14，微信 4.1.1 / WMPF 2.3.4.16512 / macOS 15.6.1 arm64 / SIP 已关）

**微信 Mac 版可以注入，全链路已验证**（`tools/mac_hook_smoke_test.py`，只读观察）：

1. **Frida 附加成功，且不需要 sudo**：SIP 关闭后普通用户即可附加 WeChatAppEx 全部进程（主进程 + Helper），无需对微信重签 `get-task-allow`。hardened runtime 不构成障碍。
2. **Interceptor 完全可用**：代码页改写正常（挂 `connect`、`mach_msg` 均安装成功并触发），事件实时回传。数据链路里 Frida 这一层没有 Mac 特有障碍。
3. **主模块名确认**：`WeChatAppEx Framework`（基址 0x119ba0000，~149MB 常驻），`Process.findModuleByName` 在 Frida 17.9.1 下工作正常。hook.js darwin 分支的模块假设对 4.x 成立。
4. **进程名陷阱**：WMPF 主进程（WeChatAppEx 可执行文件）在 Frida 里进程名报 **"WeChat"**，与微信主进程重名。挑主进程必须按可执行文件路径或父进程，不能按名字。`engine.py` 按父进程挑主进程的方法正确；`mac_wmpf_probe.py` 按 ps 路径挑也正确。
5. **Frida 17.9.1 API 陷阱**：静态 `Module.findExportByName`（无论传不传模块名）都已移除，要改用 `Module.findGlobalExportByName(name)`。hook.js 只用 `Process.findModuleByName` / `Interceptor`，不受影响；新写探针脚本时注意。
6. **偏移探测特征串全部存在于 arm64 切片**：`SendToClientFilter`、`CastToJson`、`devtools_message_filter_applet_webview.cc`、`[Perf] AppletIndexContainer::OnLoadStart` 都在（fat 二进制 332MB，含 x86_64 + arm64，运行时用 arm64 切片）。**注意**：Windows 用的断言串 `AppletIndexContainer::OnLoadStart(bool` 在 Mac release 版里没有（DCHECK 被编译掉），Mac autodetect 要改锚到 `[Perf] AppletIndexContainer::OnLoadStart` 这个日志串。

## 已改（静态改动，离线测试通过）

| 位置 | 改动 |
|---|---|
| `plugin_manager/paths.py` | 新增 `data_dir()`：Windows 仍是 `%LOCALAPPDATA%/e0e1/e0e1-wx-plugins`（Qt GenericConfigLocation），Mac 落到 `~/Library/Preferences/e0e1/e0e1-wx-plugins`；Mac 打包版日志改到 `~/Library/Logs/e0e1-wx-plugins` |
| `season_recording_insight.py`、`season_recording_replay.py`、`wechat_position_cache.py` | 不再直接拼 `LOCALAPPDATA`，统一走 `paths.data_dir()` |
| `debug_link.py` | Chrome 候选路径加 `/Applications/Google Chrome.app` |
| `session.py` | `wechat_ready()` 在 Mac 上认 `WeChat.app` 内的 `WeChatAppEx` 进程 |
| `runtime.py` | 截图式白屏黑屏恢复只在 Windows 启用（绘图环境丢失的恢复两个平台共用，见下）；退出时只在 Windows 收尾 PowerShell/Win32 控件会话 |
| `transport.py` | 顶号后自动重开游戏只在 Windows 做，Mac 交给玩家手动重开 |
| `devtools/engine.py` | `_find_wmpf_pids_darwin` 改为用 Frida 进程列表按父进程挑主进程、从进程所在 bundle 读 Info.plist；版本号兼容 `1.11633.x`，4.x 格式未知时取第一个 ≥10000 的数字段 |
| `monitor/paths.py`、`config/defaults.py`、`wechat_debug_export.py` | 微信包目录统一由 `wechat_radium_root()` 给出，Mac 为 `~/Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/radium`；主程序监控启动时清空 `wx*` 包目录的动作在 Mac 上不执行 |
| `runtime_memory.py` | 内存诊断在 Mac 上按 WeChatAppEx.app 路径统计主进程与全部子进程 |
| `plugin_manager/keep_awake.py` | 全局设置「日常托管时防熄屏（仅接电源时）」（`ui.keep_awake_on_ac`，默认关闭，只在 Mac 显示）。微信 4.1.1 收到锁屏或系统睡眠通知会主动关闭小程序窗口（2026-12-25 三次断线的系统日志都对得上），所以托管运行且接电源时用 `caffeinate -di` 阻止自动熄屏；每 5 秒查一次电源，用电池时放开。手动锁屏、合盖拦不住 |
| `plugin_manager/graphics_recovery.py` | 黑屏恢复，Windows／Mac 共用：每 5 秒读 `gl.isContextLost()`，连续 3 次为真就停下当前任务，调 `wx.restartMiniProgram` 在原窗口重启并接着托管。Mac 上重启失败只提醒手动重开。背景：微信 GPU 进程的 IOSurface 单进程上限 16384，文字画布会占着不放，2026-12-26 挂机约 4.5 小时后耗尽全黑；`wx.triggerGC` 和强制 GC 都不释放，重启小游戏后从 2354 降到约 100 |
| `tools/mac_wmpf_probe.py` | 新增只读探针：系统/架构/SIP、WeChat.app 内各 bundle 版本、进程树、签名权限；`--attach` 测试 Frida 附加并列出候选主模块 |
| `tools/mac_hook_smoke_test.py` | 注入冒烟测试：附加 → 挂 `connect`/`mach_msg` → 观察触发（2026-12-14 通过） |

测试：`python -m pytest tools/test_mac_port.py -q`（纯离线，Linux/Windows 上也能跑）。

## 数据链路还缺什么

微信 → WeChatAppEx（WMPF）→ Frida 改 OnLoadStart/CDP 过滤 → 回连 9421 → CDP。

1. ~~Frida 能否附加~~ ✅ 已实测：可附加、可挂钩、无需 root。
2. ~~主模块名~~ ✅ 已实测：`WeChatAppEx Framework`。
3. ~~偏移~~ ✅ 已完成：`tools/wmpf_autodetect/darwin.js` + `tools/config/mac/addresses.16512.json`。
   见下节。
4. **端到端 9421 待实测**：hook 能装（`hook-ready` 收到），但 `DevToolsWebSocketServer::Start`
   只在小程序打开时执行，需要人工在微信里开一次小程序才能确认端口起来。

## Mac 偏移自动检测（2026-12-14 实测通过）

两条路径并行维护，互不影响：

| 平台 | 检测脚本 | 产出配置形状 |
|---|---|---|
| Windows | `tools/wmpf_autodetect/win32.js` | `MiniAppConfigStructOffsets`（flue.dll / x64） |
| macOS | `tools/wmpf_autodetect/darwin.js` | `LoadStartHookOffset2 + StructOffset`（WeChatAppEx Framework，arm64 / x64） |

`package/devtools/offset_autodetect.py` 用 `platform_dir` 选择脚本：`detect_offsets_sync(..., platform_dir=...)`、
`normalize_detected_config(..., platform_dir=...)`、`script_path_for(platform_dir)`。`engine.py` 不再对 Mac
抛「不支持自动检测」。

`darwin.js` 实测结果（微信 4.1.1 / WMPF 2.3.4.16512，6.5 秒）：

```
arm64: LoadStartHookOffset=0x4eaf634  LoadStartHookOffset2=0x7d822e8
       CDPFilterHookOffset=0x7d7e7c4  StructOffset=1336
```

已写入 `tools/config/mac/addresses.16512.json`。

### Mac 4.x 的布局（两个架构同构）

`DevToolsWebSocketServer::Start` 入口的放行条件：

```
x0 = 配置对象
x8 = [x0 + 8]
[x8 + StructOffset] -> [+0x10] -> cmp field[+0x1e8], #1101   (scene，命中改写目标)
cmp byte[x0 + 0x29], #1                                      (remote debug 开关)
```

- `StructOffset` 在新版是 **0x538 (1336)**，旧配置里的 1376 已失效，所以不能写死。
- websocket 地址是 `std::string`（`[x8 + 0x568]`，SSO 标记在 `+0x57f`），默认值就是
  `ws://localhost:9421`，与 `package/devtools/constants.py` 的 `DEBUG_PORT` 一致 ——
  Mac 这条链路不需要像新版 Windows 那样改写 url。
- `SendToClientFilter` 的形状与 hook.js darwin 分支完全吻合：
  `bl CastToJson → cbz x0 → ldr w8,[x0,#8] → cmp w8,#6`，所以 `retval.add(8)` 那条逻辑成立。

### 迁移这类脚本时踩到的坑（都已修）

1. **Frida 的 `Memory.scanSync` 不支持 `??` 通配**，只接受字面字节。arm64 的 ADRP 预筛改成
   按 4 字节读取 `__text` 直接遍历 32 位字。
2. **JS 位运算返回有符号 32 位整数**：`0xf0026f08 & 0x9f000000` 得到负数，和 `0x90000000`
   比较永远不等。所有掩码比较都必须先 `>>> 0`。
3. **Frida 的 `imm` 操作数是 UInt64 对象**，`String()` 得到 `"1101"` 文本，直接 `=== 1101`
   永远为 false。要 `Number(String(value))`。
4. **`mem` 操作数在 x64 上不带 `size` 字段**，不能靠 `memory.size` 判断位宽，只能看助记符。
5. **`__text` 的起始 vmaddr 通常不是 0**（arm64 上是 0x4000），ADRP 页算出来的地址是段内偏移，
   字符串锚点区间却是相对模块基址，必须补这个差。
6. **指针链回溯必须带位置边界**，否则会搜到 `cmp` 之后的同寄存器 `load`，因而回溯到错误的链。
7. **`detect()` 是同步的**，不能像 `win32.js`（async）那样接 `.then()`。

### 进程名陷阱（已修）

Frida 里 **WeChatAppEx 主进程的名字会报成 `"WeChat"`**，和微信主进程重名；Helper 才是
`WeChatAppEx Helper`。按 `name.startswith("WeChatAppEx")` 过滤会把主进程排除掉，挑到 GPU Helper。
现在 `_find_wmpf_pids_darwin` 按可执行路径识别主进程
（`.../WeChatAppEx.app/Contents/MacOS/WeChatAppEx` 且路径里没有 `/Helpers/`），识别不出来才退回父进程计数。

### 探针工具

| 脚本 | 用途 |
|---|---|
| `tools/mac_wmpf_probe.py` | 系统/架构/SIP、bundle 版本、进程树、签名；`--attach` 验证附加 |
| `tools/mac_hook_smoke_test.py` | 验证 Interceptor 真能挂钩（`connect` / `mach_msg`） |
| `tools/mac_e2e_probe.py` | 注入 hook.js，等小程序打开，看 9421 是否起来并列出 CDP targets |

## 暂不支持（Mac）

微信控件点击/顶号自动重开/纯白屏与卡死恢复（Win32 + PowerShell UIA）、应用宝、PyInstaller .app 打包与自动更新（`updater.py` 仍是 PowerShell）。
