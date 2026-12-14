# macOS 适配（插件管理器）

用户决定（2026-12-14）：先做壳，再逆向微信 Mac；打包 .app 先不管，先打通数据链路。抖音 Mac、应用宝不在本轮范围。

## 已改（静态改动，离线测试通过，**未在 Mac 上实测**）

| 位置 | 改动 |
|---|---|
| `plugin_manager/paths.py` | 新增 `data_dir()`：Windows 仍是 `%LOCALAPPDATA%/e0e1/e0e1-wx-plugins`（Qt GenericConfigLocation），Mac 落到 `~/Library/Preferences/e0e1/e0e1-wx-plugins`；Mac 打包版日志改到 `~/Library/Logs/e0e1-wx-plugins` |
| `season_recording_insight.py`、`season_recording_replay.py`、`wechat_position_cache.py` | 不再直接拼 `LOCALAPPDATA`，统一走 `paths.data_dir()` |
| `debug_link.py` | Chrome 候选路径加 `/Applications/Google Chrome.app` |
| `session.py` | `wechat_ready()` 在 Mac 上认 `WeChat.app` 内的 `WeChatAppEx` 进程 |
| `runtime.py` | 白屏黑屏恢复只在 Windows 启用；退出时只在 Windows 收尾 PowerShell/Win32 控件会话 |
| `transport.py` | 顶号后自动重开游戏只在 Windows 做，Mac 交给玩家手动重开 |
| `devtools/engine.py` | `_find_wmpf_pids_darwin` 改为用 Frida 进程列表按父进程挑主进程、从进程所在 bundle 读 Info.plist；版本号兼容 `1.11633.x`，4.x 格式未知时取第一个 ≥10000 的数字段 |
| `tools/mac_wmpf_probe.py` | 新增只读探针：系统/架构/SIP、WeChat.app 内各 bundle 版本、进程树、签名权限；`--attach` 测试 Frida 附加并列出候选主模块 |

测试：`python -m pytest tools/test_mac_port.py -q`（纯离线，Linux/Windows 上也能跑）。

## 数据链路还缺什么（待实测）

微信 → WeChatAppEx（WMPF）→ Frida 改 OnLoadStart/CDP 过滤 → 回连 9421 → CDP。Mac 上的未知项：

1. **Frida 能否附加**：微信是 hardened runtime，未关 SIP 时附加大概率被拒，需要关 SIP 或对 WeChatAppEx 重签 `get-task-allow`。探针的 `attach_error` 会回答这一点。
2. **主模块名**：`hook.js` 在 darwin 上找 `WeChatAppEx Framework`（来自微信 3.x 时代的上游代码），微信 4.x 未确认。
3. **偏移**：`tools/config/mac/` 一份都没有。`hook.js` 的 darwin 分支是旧版结构（`LoadStartHookOffset2` + `StructOffset`），新版 WMPF 在 Windows 上已改走 `MiniAppConfigStructOffsets`，Mac 4.x 走哪条要看二进制。需要在 Mac 上用 `tools/wmpf_autodetect` 同样的特征（字符串 xref：`SendToClientFilter`、`AppletIndexContainer::OnLoadStart`、`devtools_message_filter_applet_webview.cc`）找 arm64/x64 偏移。
4. 拿到偏移后放 `tools/config/mac/addresses.{版本}.json`，`engine.py` 会自动读取；之后的 CDP、JS 运行时、功能代码与 Windows 共用。

## 暂不支持（Mac）

微信控件点击/自动重开/白屏恢复（Win32 + PowerShell UIA）、应用宝、PyInstaller .app 打包与自动更新（`updater.py` 仍是 PowerShell）。
