# 酆都拍卖

发行版与调试版都提供“酆都拍卖”；鬼门关“拍卖助手”仍只在调试版提供，发行版中酆都拍卖提升为顶层节点。独立开关 `ui.fengdu_auction_poll` 默认为关闭。

游戏入口：阴司 → 拍卖行 → 酆都战场。

## 上架前预选

酆都拍品由游戏配置决定，与名次无直接关系（0.1.83 配置缓存）：

- `TheaterCfg`：4 个战场段位（初级／进阶／高级／王者），`theaterAuction` 为战场拍品（如随机顶级天书、影幕·修罗劫），`auctionReward` 指向阴司拍品分组。
- `TheaterAuctionCfg`：`{group, num, auctionId}`，按本阴司**累计魂魄**（`auctionPoints`）分档（1万／2万／4万／7.5万／10万／12.5万／16万／20万，视段位而定）。
- `AuctionCfg`：拍品名称与一口价（`finalPrize`）。

面板提供“战场段位”和“累计魂魄档位”两个选择，默认自动：战场进行中读本地战场数据；结算清空后，点击“打开拍卖并读取”或进场时，按游戏拍卖奖励页同款请求（`getSimpleInfo`、`getBattlefieldLegionRank` 周榜）查询一次结算段位与魂魄，轮询不发请求。目录 = 所选段位战场拍品 + 累计魂魄达到的**各档**拍品（按累计计算），同一 cfgId 按序号展开为 `cfgId:序号`，与真实列表排序一致。实际未上架的拍品在匹配时跳过，不会误买。

勾选后点击开始即预约：开拍前 1 分钟（周一 20:00 北京时间前）自动进入酆都页签，按商品、序号和一口价匹配真实拍品，并按每件拍品真实的 `activeTime` 在开拍前 100ms 下单，每件最多 2 次、间隔 100ms。只绑定未结束的拍品，上一场缓存不会误绑。预约后开拍前 1 分钟起以及购买期间，日常调度暂停其他任务，直到拍卖结束。鬼门关拍卖助手的预约同样改为开拍前 1 分钟才进场。

日常“定时拍卖准备”中的“酆都拍卖准备”在发行版同样可用。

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
