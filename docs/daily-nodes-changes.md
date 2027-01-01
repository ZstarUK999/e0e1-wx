# 日常自动化扩展：改动清单（交接用）

> 面向接手排查/继续开发的 Agent。需求与规则见 `docs/daily-nodes-design.md`，本文只写"改了什么、为什么、还有什么没验证"。
>
> 状态：代码写完、单测通过，**除体力扫荡链路外，新功能尚未在真实游戏里跑通**。最近一次实跑报
> `Unable to instantiate chunks:///_virtual/cc from undefined`，已修（见「3. 已知问题」第二段）。

## 一、改动总览

| 层 | 文件 | 说明 |
|---|---|---|
| 游戏运行时 | `package/daily_tasks/routine_runtime.js`（新） | 三个节点的全部 UI 操作 |
| 游戏运行时 | `package/daily_tasks/sweep_runtime.js` | 升级弹窗处理、扩展页面白名单、routine 实例获取 |
| 游戏运行时 | `package/plugin_manager/plugin_runtime.js` | 操作前缀 → 需要加载哪个功能脚本 |
| 任务层 | `package/daily_tasks/routine.py`（新） | 节点执行器 + 每日缓存驱动 |
| 任务层 | `package/daily_tasks/routine_items.py`（新） | 每个小项的判断/执行 |
| 任务层 | `package/daily_tasks/progress.py`（新） | 按角色+游戏日的完成缓存 |
| 任务层 | `package/daily_tasks/station_pool.py`（新） | 无常驿站 27 件商品池静态快照 |
| 任务层 | `package/daily_tasks/energy.py` | 扫荡升级时体力不降也能确认成功 |
| 配置 | `package/plugin_manager/store.py` | 三个新任务默认值、`ui.gold_reserve` |
| 配置 | `package/daily_tasks/config.py` | 新参数校验 |
| 装配 | `package/plugin_manager/lazy_runtime.py` | 注册 routine 功能 |
| 装配 | `package/plugin_manager/automation.py` | 注册三个任务处理器 |
| 装配 | `package/plugin_manager/transport.py` | 长操作用 150 秒超时 |
| 装配 | `package/plugin_manager/resident.py` | routine_call 读写分流 |
| GUI | `package/plugin_manager/window.py` | 左侧树重组、三个新节点、两个信号 |
| GUI | `package/plugin_manager/panels.py` | 驿站勾选表、斗法勾选表、巅峰斗法板块 |
| GUI | `package/plugin_manager/runtime.py` | 名单/在售的只读拉取 |
| 测试 | `tools/test_routine_nodes.py`（新） | 10 项 |
| 测试 | `tools/test_sweep_runtime.cjs` 等 | 升级弹窗、树结构、任务数量 |
| 工具 | `tools/js/hero_level_up_probe.js`（新） | 只读探测升级弹窗按钮 |

## 二、逐项说明

### 1. 左侧树重组（window.py）

顶层从 16 个收成 10 个，用一张 `tree_layout` 表驱动（key / 标题 / 子节点元组）：

- 血月战场 → 血月数据透视、血月积极度考核、战旗升级、语音配置
- 玩家信息透视 → 阴司透视
- 拍卖助手 → 酆都拍卖（仅调试版）
- 日常自动化 → 日常扫荡、鬼仆、阴墟墓葬、**黄泉集市、固定玩法、阴司日常**、定时斗法、定时拍卖准备

规则：根页面自身也是页面；根页面被构建期开关关掉时，子节点**提升为顶层**而不是消失；
默认只展开 daily 和 battle_assist。

### 2. 升级弹窗（sweep_runtime.js + energy.py）

游戏流程：奖励弹窗关闭动画结束后，若 `UIHelper.popLevel` 为真就弹 HeroLevelUp。

- `dismissRewards()` 末尾改为调用 `dismissLevelUp()`：等页面出现 → 点它自己绑定的关闭按钮（`closeControl(screen,'close')`）→ 等消失。失败时把**页面里所有按钮及其 clickEvents**写进 `ui_diagnostics` 再抛 uncertain。
- `sweep()` 的成功判定：次数增加 且（体力下降 或 等级上升），返回值多加 `level` / `level_before`。
- `energy.py::perform`：`after_count > before_count` 且（体力下降或等级上升）才算确认。
- 单测：`test_sweep_runtime.cjs` 的 "sweep that levels up…"、`test_energy_task.py` 的两条。

**未验证**：关闭按钮是不是靠 clickEvents 绑的 close。若实跑报"升级弹窗关闭失败"，日志里有按钮清单，据此改 `closeControl`。

### 3. 已知问题（本轮修复）

第一处：`routine_runtime.js` 早期版本把 cc 拼成 `chunks:///_virtual/cc`，导致
Unable to instantiate 报错。已改为 `g.System.import('cc')`。

第二处：routine 功能脚本虽被注入，但 `plugin_runtime.js` 的 `requirements()` 和
`sweep_runtime.js` 的实例获取都没接上，导致所有新操作落到"未知操作"。现在：

- `requirements()` 认识 routine_ / market_ / privilege_ / cross_arena_ / legion_ / five_prison_ /
  black_fog_ / tomb_quick_ / ghost_gate_ / arena_rank_ 前缀；
- `routineRuntime()` 改为 async，必要时 `resident.ensure('routine')`；
- `lazy_runtime.operation_features` 同步更新，且把 routine 分支放在 daily 之前（否则 `arena_rank_list` 会被 arena_ 抢走）。

### 4. 三个新节点

**执行模型**（routine.py）：

1. 读 `routine_clock` 拿角色 ID、服务器时间、跨天时间；
2. 用「角色ID + 游戏日」打开 `daily-progress.json`，跨天/换角色整体失效；
3. 按 `routine_items.item_runners()` 顺序跑小项，每个小项返回 done / skip / pending；
4. done、skip 写缓存，当天不再做；pending 不写，记下最早的下次检查时间；
5. 全部小项都 done/skip 时节点返回 success，否则 waiting + 剩余项清单。

时间点小项**不阻断**同节点内其他小项（砍一刀等 20:00，但报名、签到照做）。

**黄泉集市**（routine_market）：驿站按池勾选购买（AD 直接买、REDEEM 看黄金和保留线）→
用完刷新次数 → 路边拾遗 → 每周限购、法器和鬼仆商店每日赠礼（视频项仅免广告时领取，待真机验证）→ 特权卡（月卡/终身卡/三尸/法器；摸金、挂机、鬼仆无每日领取）。
关闭「领取每日体力」（`claim_daily_energy`，默认开）时，每日奖励含体力的特权卡整张不领，其他卡照领；当天重新打开会补领。

**固定玩法**（routine_fixed）：五行狱（有新难度就快速挑战两次，两次吃完当天次数即完成；没有就扫荡；攻击不达标跳过）→
黑雾之境（有新关卡可解锁就跳过扫荡）→ 阴墟墓葬快速收获（免费优先，黄金次数看配置和保留线）。

**阴司日常**（routine_legion）：记录成员贡献（每天一次，存 legion_contrib.json，算法见 legion_contrib.py）→ 签到 → 俸禄（每小时复查，直到全部档位已领）→ 黄泉货舫 → 阴司通宝 → 砍一刀（20:00 后超 50 人买，23:00 负价也买）→
鬼门关（只在备战阶段，10:00 起选强化等级最高分路入驻，不设最低等级，满员退次高；只用铜钱次数强化）→
巅峰斗法（报名/预报名；正赛期间在"当天 24:00 与结算开始中较早者"前 N 分钟挑战，按积分从高到低，每人每天一次）。

### 5. 斗法名单

- 普通斗法：`arena_rank_list` 直接调 `RankService.getTypeRank` 取前 20（ID / 名称 / 阴司），面板勾选；旧的 ID 文本框已移除。
- 巅峰斗法：`cross_arena_members` 取分组名单（`getGroupInfo`，含 legionName），单独一份勾选，另有"不挑战本阴司"开关。
- 隐藏规则：`routine.HIDDEN_PLAYER_IDS = {12402987}`，在任何排除逻辑前后都剔除，界面只显示一行说明。

### 6. 黄金保留线

`ui.gold_reserve`，默认 8000。驿站兑换、快速收获付费次数、买巅峰券前都检查；三种节点的面板里也能各自覆盖。

### 7. 日志

- 每个小项的完成/跳过原因/关键数值 → INFO（logger 名 `plugin_manager.routine`）
- 异常 → ERROR 带堆栈
- UI 步骤 → ui_diagnostics 回执，transport 会逐条打 INFO `UI诊断：`

## 三、测试现状

| 套件 | 结果 |
|---|---|
| node --test tools/test_sweep_runtime.cjs | 91 通过 |
| pytest tools/test_routine_nodes.py | 10 通过 |
| pytest tools/test_plugin_gui.py | 52 通过 |
| pytest tools/test_plugin_runtime.py tools/test_plugin_features.py | 83 通过 |
| 抖音侧（test_douyin_*.cjs / .py） | 3 + 17 通过 |

仓库里原本就红的一条：`test_plugin_gui.py::test_mine_groups_and_arena_validation`（改动前已失败，与本次无关）。

## 四、需要继续查的点

1. **真实按钮字段**：驿站商品控件（RandomShopItem / ShopItem）、特权领取按钮（button_mouth / button_life）、
   鬼门关塔接口（getTowerData 参数形态）、巅峰确认页（button_challenge）都是按源码推测的，第一次实跑要盯日志。
2. **五行狱快速挑战**：DungeonComfireUI.button_start 与 SkipAtkUI.btn_Skip 之后奖励弹窗的顺序未实测。
3. **黑雾之境**：label_times 的文本格式（"剩余挑战次数: 3/3"）用 split('/') 解析，若格式变了会静默跳过扫荡。
4. **缓存与"测试执行"**：手动测试也走缓存，当天已完成的小项不会重跑。若要强制重跑，需要额外加一个"清空当日缓存"的入口（未实现）。
5. **five_prison_state**：已在 readOnly / stopAllowed 名单里但运行时没实现，若被调用会报未知操作。
6. **tomb_quick_run 的免费次数判定**：用 `getQuickDigInfo().cost.num === 0` 判断是否免费，未在真实账号上验证过三尸/法器两套价格表。
