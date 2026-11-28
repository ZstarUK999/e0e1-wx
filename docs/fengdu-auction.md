# 酆都拍卖

源码／调试版在“拍卖助手”旁新增独立根节点“酆都拍卖”，沿用现有拍卖助手的发行版隐藏规则。独立开关 `ui.fengdu_auction_poll` 默认为关闭，不启动后台读取，也不启动购买任务。

游戏入口：阴司 → 拍卖行 → 酆都战场。开启助手开关后读取当前列表，勾选拍品并点击开始。使用服务器 `activeTime` 判断开拍，支持已经开拍但未结束的拍品；每件最多发送三次一口价请求，间隔 50ms。切换离开酆都页签、连接心跳超过 5 秒、月限购已满或手动停止时终止后续购买。不会自动进入页面或自动选择拍品。

## 本地代码依据

抖音本地缓存版本 0.1.77：`C:\Users\AshenZhou\AppData\Roaming\douyin\microGameCache\resource\packages\tt310e47b3ae06acc002\0.1.77\subpackages\game\game.js`。

SHA256：`b89b8a4a15e4d201c3dd13ad700d5a0a74f2929de89d3a20b2290d4fb1d05d3e`。

- `ui-legion-auction.ts`：`_curSelect === 1` 为酆都页签，使用 `Legion.theaterAuctionList`。
- `legion-module.ts`：`requestTheaterAuctionList()` 调用 `AuctionService.getTheaterAuctionList`，返回 `resp.itemList`；`finalPrice` 的参数仍为 `{id,cfgId}`。
- `ui-legion-auction-iem-sell.ts`：按 `activeTime` 等待开拍，按 `finalTime` 显示结束时间；对拍品配置检查 `isServerAuctionLimitReached(cfgId)`。
- 鬼门关的预览标记 `_isRealAuctionData` 不能用于判断酆都数据是否为真实拍品。酆都直接使用真实 ID，与鬼门关列表和运行实例分离。

共享同一套 Qt 面板与购买调度实现，通过 `kind='theater'` 区分。CDP 和抖音静态桥接均支持该类型。对原拍卖列表增加 `warAuctionList` 兼容，以适配 0.1.77 拆分后的模块字段。

## 验证

使用假游戏／临时配置运行拍卖、Qt GUI、独立开关、抖音桥接及运行服务测试：141 项通过。原拍卖 Node.js 回归与新增酆都拍卖 Node.js 回归通过。两个原有日常时间默认值测试在未修改代码上同样失败，未包含在通过项中。

未连接真实游戏、未发送真实购买请求，服务器权限与实际结算结果仍以游戏响应为准。
