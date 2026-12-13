# 脸谱对比 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在插件管理器新增只读节点「脸谱对比」：读取斗法方案的脸谱，按客户端天书伤害公式逐槽位给出候选脸谱的伤害变化；另提供不依赖游戏的手动 A/B 对比。

**Architecture:** 游戏内只读取数据（`face_mask_runtime.js` → `readFaceMask(g)`），不计算；Python 纯函数模块 `face_mask_model.py` 实现公式与换件计算；`face_mask.py` 提供面板与读取功能，接法与「战旗升级」完全一致（CDP 直接 evaluate、抖音走静态桥 RPC）。

**Tech Stack:** Python 3.11 / PySide6 / pytest；游戏侧原生 JS（Node `vm` 夹具测试）。

**Spec:** `docs/superpowers/specs/2026-12-12-face-mask-compare-design.md`

---

## 静态核对结论（0.1.82，写计划时已确认）

| 事实 | 出处 |
|---|---|
| `ROLE.equipment` = GDEquipment：`slot: Map<槽,eid>`（方案0）、`bag: Map<eid,GDEquipmentItem{id,configId,level,entry[{id,value,unlock}],flag}>`、`plan: Map<方案ID,{planName,slot:Map}>`、`usePlan`、`level: Map<槽,等级>`、`suit` | `GDEquipment`、`GdEquipmentPlan` 定义 |
| 脸谱实际等级 = `min(槽位等级 equipment.level.get(equipmentType), cfg.levelLimit)`；基础属性 = `cfg.LevelGrowthAttr[等级]` | `EquipmentCell.level` getter、`getBaseAttr` |
| 斗法方案 = `ROLE.battlePlanConf.get(19 竞技场 / 28 跨服斗法场)`，值为 `Map<PlanType,方案ID>`，`PlanType.equipment = 4` | `crossArena.getPlanConf`、`PlanType` 枚举 |
| 角色属性 `ROLE.hero.attribute = GDAttribute{attributes: Map, moduleAttr: Map<ModuleAttrType,…>}`，`ModuleAttrType.equipment = 6` | `GDAttribute`、`ModuleAttrType` |
| `AttrCfg.parse`：`AttrParseType.percent = 2`；百分比类原值 ÷ 10000 得到战斗小数（117 原值 1500 = 15%） | `AttrParseType`、`docs/player-pvp-estimate.md` |
| 套装：`EquipmentCfg.equipSuit`（link 后为 `EquipmentSuitCfg` 对象）→ `{id,suitName,suitSkill,activeNum}`；`EquipmentSuitSkillCfg{id,suitName,suitAttr,skillId,power,desc}` | 配置类定义 |

**未确认、由 Task 1 实测决定的形状：** `moduleAttr.get(6)` 的值结构；`LevelGrowthAttr[i]`、`suitAttr` 的容器形状（Map / 数组 / 对象）；`activeNum` 与 `suitSkill` 是单值还是数组；词条 `unlock` 是否等于"生效"。Task 3 的 `attrMap` 归一化已兼容 Map、`[[id,v]]`、`[Map]`、普通对象四种形状；若 Task 1 发现其他形状，在 Task 3 补对应分支和夹具。

## 文件结构

- Create `tools/js/face_mask_probe.js` —— 一次性只读探测脚本（DevTools 控制台运行）。
- Create `package/plugin_manager/face_mask_model.py` —— 公式、属性换算、换件与手动对比（纯函数）。
- Create `package/plugin_manager/face_mask_runtime.js` —— `readFaceMask(g)`，只读。
- Create `package/plugin_manager/face_mask.py` —— `FaceMaskPanel`、`FaceMaskFeature`。
- Modify `package/plugin_manager/transport.py`、`douyin.py`、`douyin_bridge.js` —— `face_mask_read` 读取通道。
- Modify `package/plugin_manager/window.py`、`runtime.py` —— 页面与功能接入。
- Modify `tools/build_exe.py` —— 打包资源与面板开关。
- Create `tools/test_face_mask.py`、`tools/test_face_mask.cjs`。
- Modify `docs/superpowers/specs/2026-12-12-face-mask-compare-design.md` —— 回填实测结论。

测试命令（仓库根目录）：
- Python：`.venv/Scripts/python -m pytest tools/test_face_mask.py -q`
- JS：`node tools/test_face_mask.cjs`

---

### Task 1: 实测数据形状（闸门）

**Files:**
- Create: `tools/js/face_mask_probe.js`

- [ ] **Step 1: 写探测脚本**

```js
// ==UserScript==
// @name 脸谱对比数据探测
// @description 只读：打印脸谱背包、方案、槽位等级、斗法方案、角色属性/模块属性和相关配置的实际形状。不发任何请求。
// @match *
// @run-at document-start
// @e0e1-mode once
// ==/UserScript==

(async () => {
  const frame = document.querySelector('iframe[name=gameContext]');
  const g = globalThis.System ? globalThis : frame && frame.contentWindow;
  if (!g || !g.System) { console.error('[face-probe] 未找到游戏全局'); return; }
  const chunk = n => g.System.import('chunks:///_virtual/' + n);
  const [cfg, { ROLE }] = await Promise.all([chunk('configs.ts'), chunk('server-data.ts')]);
  const kind = v => v instanceof Map ? 'Map' : Array.isArray(v) ? 'Array' : typeof v;
  const peek = v => {
    if (v instanceof Map) return { kind: 'Map', size: v.size, first: Array.from(v.entries()).slice(0, 3).map(([k, x]) => [k, peek(x)]) };
    if (Array.isArray(v)) return { kind: 'Array', length: v.length, first: v.slice(0, 3).map(peek) };
    if (v && typeof v === 'object') return { kind: v.constructor && v.constructor.name, keys: Object.keys(v).slice(0, 20),
      sample: Object.fromEntries(Object.entries(v).slice(0, 8).map(([k, x]) => [k, typeof x === 'object' ? kind(x) : x])) };
    return v;
  };
  const eq = ROLE.equipment;
  const attr = ROLE.hero && ROLE.hero.attribute;
  const usePlanSlots = eq.usePlan === 0 ? eq.slot : eq.plan.get(eq.usePlan) && eq.plan.get(eq.usePlan).slot;
  const firstEid = usePlanSlots && Array.from(usePlanSlots.values())[0];
  const item = firstEid && eq.bag.get(firstEid);
  const row = item && cfg.EquipmentCfg.getById(item.configId);
  const suit = row && row.equipSuit;
  const suitSkillIds = suit ? [].concat(suit.suitSkill || []) : [];
  const out = {
    roleId: ROLE.id,
    equipment: { usePlan: eq.usePlan, slot: peek(eq.slot), plan: peek(eq.plan), level: peek(eq.level), suit: peek(eq.suit), bagSize: eq.bag.size },
    item: peek(item), entry0: item && peek(item.entry[0]),
    cfgRow: row && { id: row.id, name: row.name, equipmentType: row.equipmentType, levelLimit: row.levelLimit,
      LevelGrowthAttr: peek(row.LevelGrowthAttr), growthAtSlotLevel: peek(row.LevelGrowthAttr && row.LevelGrowthAttr[eq.level.get(row.equipmentType)]),
      equipSuit: peek(suit) },
    entryCfg: item && item.entry[0] && peek(cfg.EquipmentEntryCfg.getById(item.entry[0].id)),
    suitSkills: suitSkillIds.map(id => peek(cfg.EquipmentSuitSkillCfg.getById(id))),
    battlePlanConf: { arena: peek(ROLE.battlePlanConf.get(19)), crossArena: peek(ROLE.battlePlanConf.get(28)) },
    heroAttribute: attr ? { attributes: peek(attr.attributes), a117: attr.attributes.get(117), a118: attr.attributes.get(118),
      moduleAttr: peek(attr.moduleAttr), module6: peek(attr.moduleAttr && attr.moduleAttr.get(6)) } : '缺少 ROLE.hero.attribute',
    attrCfg: [2, 3, 104, 117, 118, 123].map(id => { const r = cfg.AttrCfg.getById(id); return r && { id, name: r.name, parse: r.parse }; }),
  };
  g.__faceMaskProbe = out;
  console.log('[face-probe]', JSON.stringify(out, null, 1));
})();
```

- [ ] **Step 2: 在游戏中运行并记录**

在抖音游戏大厅打开 DevTools 控制台（或用工具的 JS 注入执行该脚本），复制 `[face-probe]` 输出。逐条核对并记到 spec 的「数据获取」小节：

1. `equipment.bagSize` > 已穿件数（证明 `bag` 含未穿脸谱）。
2. `growthAtSlotLevel`、`suitSkills[*].suitAttr`、`module6` 的容器形状。
3. `equipSuit.activeNum` / `suitSkill` 是单值还是数组。
4. `battlePlanConf.arena` 是否为 `Map` 且含键 4。
5. `a117` 原值与游戏界面显示的 PVP 增伤百分比是否满足 原值 ÷ 100 = 百分比。

**闸门：** 1、4、5 任一不成立，停止后续任务，带探测输出回到设计讨论。2、3 只影响 Task 3 归一化分支。

- [ ] **Step 3: Commit**

```bash
git add tools/js/face_mask_probe.js docs/superpowers/specs/2026-12-12-face-mask-compare-design.md
git commit -m "脸谱对比：只读数据形状探测脚本"
```

---

### Task 2: 公式与换件模型

**Files:**
- Create: `package/plugin_manager/face_mask_model.py`
- Test: `tools/test_face_mask.py`

快照格式（Task 3 产出，本任务的输入）：

```python
{
  'roleId': '123', 'name': '角色名', 'asOf': 1765500000000,
  'attrs': {'117': 1500, ...},                 # 角色总属性原值
  'moduleEquipment': {'117': 500, ...} | None, # 游戏装备模块属性原值（用于扣除与核对）
  'attrMeta': {'117': {'name': 'PVP增伤', 'percent': True}, ...},
  'slotLevels': {'1': 60, ...}, 'slotNames': {'1': '1号位', ...},
  'usePlan': 0, 'arenaPlan': 2, 'crossArenaPlan': None,
  'planNames': {'0': '默认', '2': '斗法'},
  'plans': {'0': {'1': 11, ...}, '2': {'1': 12, ...}},  # 方案 → 槽 → eid
  'faces': {'11': {'eid': 11, 'cfgId': 9001, 'name': '…', 'slot': 1, 'quality': 5, 'star': 3,
                   'levelLimit': 80, 'suit': 501, 'growth': [{'117': 100}, ...],
                   'entries': [{'attr': 117, 'value': 300, 'unlock': True, 'name': '…'}]}},
  'suits': {'501': {'name': '二郎', 'tiers': [{'need': 8, 'attrs': {'117': 1000}, 'skillId': 0, 'desc': '…'}]}},
}
```

- [ ] **Step 1: 写失败测试**

```python
"""脸谱对比：公式、换件、手动对比。"""
import pytest

from package.plugin_manager import face_mask_model as m


def test_zones_follow_client_formula_and_floors():
    attrs = {m.ATK_ABS: 1000, m.ATK_PCT: 0.5, m.ATK_ABS_PVP: 100, m.ATK_PCT_PVP: 0.1,
             201: 0.2, 209: 0.1, m.DMG_ALL: 0.3, m.SKILL_CRIT: 1.2, m.SKILL_CRIT_PWR: 0.5, 217: 0.1,
             m.DMG_RARESKILL: 0.4, 235: 0.05, m.DMG_PVP: 0.2, m.DMG_ALL_FINAL: 0.1, m.DMG_ALL_FINAL_PVP: 0.05}
    z = m.zones(attrs, element='fire', quality='gold', opponent_pvp_red=0.3)
    assert z['atk'] == pytest.approx(1100 * 1.6)
    assert z['element'] == pytest.approx(1.3)
    assert z['dmg'] == pytest.approx(1.3)
    assert z['crit'] == pytest.approx(1 + 1.0 * 0.6)       # 技暴率封顶 1
    assert z['type'] == pytest.approx(1.45)
    assert z['pvp'] == pytest.approx(0.9)
    assert z['final'] == pytest.approx(1.15)
    assert z['floors'] == []
    low = m.zones({m.DMG_PVP: 0.0, m.DMG_ALL: -0.9}, opponent_pvp_red=0.8)
    assert low['pvp'] == 0.5 and low['dmg'] == 0.25
    assert low['floors'] == ['dmg', 'pvp']
    # 最终区无属性时等于 1，不算触底
    assert 'final' not in m.zones({}).get('floors')


def test_water_element_and_purple_quality_use_their_own_attrs():
    z = m.zones({201: 0.5, 202: 0.2, 233: 0.3, 235: 0.9}, element='water', quality='purple')
    assert z['element'] == pytest.approx(1.2)
    assert z['type'] == pytest.approx(1.3)


def snapshot():
    return {
        'roleId': '1', 'name': '测试', 'asOf': 0,
        'attrs': {'2': 1000, '3': 0, '117': 3000, '118': 2000, '104': 0},
        'moduleEquipment': {'117': 1500},
        'attrMeta': {'2': {'name': '基础攻击', 'percent': False}, '3': {'name': '攻击', 'percent': True},
                     '104': {'name': '全增伤', 'percent': True}, '117': {'name': 'PVP增伤', 'percent': True},
                     '118': {'name': 'PVP减免', 'percent': True}, '112': {'name': '灼烧增伤', 'percent': True}},
        'slotLevels': {'1': 10, '2': 10}, 'slotNames': {'1': '1号位', '2': '2号位'},
        'usePlan': 0, 'arenaPlan': 0, 'crossArenaPlan': None,
        'planNames': {'0': '默认'},
        'plans': {'0': {'1': 11, '2': 21}},
        'faces': {
            '11': {'eid': 11, 'cfgId': 1, 'name': '二郎甲', 'slot': 1, 'quality': 5, 'star': 3, 'levelLimit': 20, 'suit': 7,
                   'growth': [{}] * 10 + [{'117': 500}] + [{}] * 10, 'entries': [{'attr': 117, 'value': 250, 'unlock': True, 'name': 'PVP'}]},
            '21': {'eid': 21, 'cfgId': 2, 'name': '二郎乙', 'slot': 2, 'quality': 5, 'star': 3, 'levelLimit': 20, 'suit': 7,
                   'growth': [{}] * 10 + [{'117': 500}] + [{}] * 10, 'entries': [{'attr': 117, 'value': 250, 'unlock': False, 'name': 'PVP'}]},
            '12': {'eid': 12, 'cfgId': 3, 'name': '悟空甲', 'slot': 1, 'quality': 5, 'star': 4, 'levelLimit': 5, 'suit': 8,
                   'growth': [{}] * 5 + [{'117': 900}], 'entries': [{'attr': 112, 'value': 100, 'unlock': True, 'name': '灼烧'}]},
            '13': {'eid': 13, 'cfgId': 4, 'name': '普通甲', 'slot': 1, 'quality': 4, 'star': 0, 'levelLimit': 20, 'suit': None,
                   'growth': [{}] * 10 + [{'104': 2000}] + [{}] * 10, 'entries': []},
        },
        'suits': {'7': {'name': '二郎', 'tiers': [{'need': 2, 'attrs': {'117': 250}, 'skillId': 0, 'desc': '2件'}]},
                  '8': {'name': '悟空', 'tiers': [{'need': 2, 'attrs': {}, 'skillId': 99, 'desc': '条件效果'}]}},
    }


def test_slot_level_capped_by_level_limit_and_only_unlocked_entries():
    s = m.prepare(snapshot())
    assert s.face_attrs(11) == {117: pytest.approx(0.075)}       # 500+250，等级10
    assert s.face_attrs(21) == {117: pytest.approx(0.05)}        # 词条未解锁
    assert s.face_attrs(12) == {117: pytest.approx(0.09), 112: pytest.approx(0.01)}  # 等级被 levelLimit=5 截断


def test_compare_replaces_one_slot_and_recounts_suits():
    result = m.compare_slots(snapshot())
    base = result['base']
    # 非脸谱 = 0.30 - 0.15(模块)；斗法方案 = 0.075 + 0.05 + 套装 0.025 = 0.15 → 0.30
    assert result['baseAttrs'][117] == pytest.approx(0.30)
    assert result['opponentPvpRed'] == pytest.approx(0.20)
    assert base['pvp'] == pytest.approx(1.10)
    slot1 = next(r for r in result['rows'] if r['slot'] == 1)
    assert slot1['current']['eid'] == 11
    names = [c['face']['name'] for c in slot1['candidates']]
    assert names == ['普通甲', '悟空甲']        # 按 Δ 降序
    wukong = slot1['candidates'][1]
    # 换悟空：-0.075 +0.09，二郎 2 件失效 -0.025 → 0.29
    assert wukong['attrs'][117] == pytest.approx(0.29)
    assert wukong['delta'] == pytest.approx(1.09 / 1.10 - 1)
    assert '二郎' in wukong['suitNote'] and '失效' in wukong['suitNote']
    assert '悟空' not in wukong['suitNote'] or '条件' in wukong['suitNote']
    assert '灼烧' in wukong['note']
    putong = slot1['candidates'][0]
    # 换普通：117 = 0.15+0.05 = 0.20 → PVP区 1.00；全增伤 +0.2 → 增伤区 1.20
    assert putong['delta'] == pytest.approx(1.2 / 1.10 - 1)


def test_module_check_reports_mismatch_between_computed_and_game_equipment_attrs():
    s = snapshot()
    assert m.compare_slots(s)['check'] == []
    s['moduleEquipment'] = {'117': 1400}
    assert m.compare_slots(s)['check'] == [117]


def test_arena_plan_differs_from_use_plan_swaps_face_contribution():
    s = snapshot()
    s['plans']['2'] = {'1': 13, '2': 21}
    s['arenaPlan'] = 2
    r = m.compare_slots(s)
    # 非脸谱 117=0.15；斗法方案 117=0.05（乙，二郎只 1 件），104=0.2
    assert r['baseAttrs'][117] == pytest.approx(0.20)
    assert r['baseAttrs'][104] == pytest.approx(0.20)
    assert r['planId'] == 2


def test_opponent_override_and_missing_module_fallback():
    s = snapshot()
    s['moduleEquipment'] = None
    r = m.compare_slots(s, opponent_pvp_red=0.5)
    assert r['opponentPvpRed'] == 0.5
    assert r['baseAttrs'][117] == pytest.approx(0.30)
    assert r['check'] == []


def test_manual_compare_with_and_without_face_a_included():
    mine = {'dmg_pvp': 30, 'dmg_pvp_red': 20, 'dmg_all': 10}
    a = [('dmg_pvp', 5)]
    b = [('dmg_all', 8)]
    r = m.compare_manual(mine, a, b, includes_a=True)
    # 基准（去掉 A）：pvp 0.25，dmg 0.10；A：pvp 1.10/dmg 1.10；B：pvp 1.05/dmg 1.18
    assert r['a']['index'] / r['b']['index'] == pytest.approx((1.10 * 1.10) / (1.05 * 1.18))
    assert r['better'] == 'B'
    assert r['delta'] == pytest.approx((1.05 * 1.18) / (1.10 * 1.10) - 1)
    r2 = m.compare_manual(mine, a, a, includes_a=False)
    assert r2['better'] == '相同'
    r3 = m.compare_manual(mine, a, b, includes_a=True, opponent_pvp_red=50)
    assert r3['opponentPvpRed'] == pytest.approx(0.5)
    assert r3['a']['pvp'] == pytest.approx(0.80)
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q`
Expected: FAIL，`ImportError: cannot import name 'face_mask_model'`

- [ ] **Step 3: 实现**

```python
"""脸谱对比：按客户端天书伤害公式比较脸谱。纯函数，不接触游戏。

公式出处（0.1.82）：formula.ts calcDamage、damage-context.ts calcDmgRate。
对手假设：只有 PVP 减伤（118），默认等于我方斗法方案基准值；其余防御为 0。
元素假设：所有天书同一元素，默认火。
"""
from __future__ import annotations

from dataclasses import dataclass

ATK_ABS, ATK_PCT, ATK_ABS_PVP, ATK_PCT_PVP = 2, 3, 19, 20
DMG_ALL, SKILL_CRIT, SKILL_CRIT_PWR = 104, 106, 107
DMG_BURN = 112
DMG_RARESKILL, DMG_PVP, DMG_PVP_RED = 115, 117, 118
DMG_ALL_FINAL, DMG_ALL_FINAL_PVP = 123, 129
# 元素：名称、元素增伤、天书元素增伤、元素技暴伤
ELEMENTS = {'fire': ('火', 201, 209, 217), 'water': ('水', 202, 210, 218),
            'wind': ('风', 203, 211, 219), 'soil': ('土', 204, 212, 220)}
QUALITIES = {'gold': ('金', 235), 'purple': ('紫', 233)}
ZONES = (('atk', '攻击'), ('element', '元素区'), ('dmg', '增伤区'), ('crit', '技暴期望'),
         ('type', '类型区'), ('pvp', 'PVP区'), ('final', '最终区'))
EPS = 1e-9


def relevant_attrs(element='fire', quality='gold'):
    _, e_dmg, e_rare, e_crit = ELEMENTS[element]
    return (ATK_ABS, ATK_PCT, ATK_ABS_PVP, ATK_PCT_PVP, e_dmg, e_rare, DMG_ALL, SKILL_CRIT,
            SKILL_CRIT_PWR, e_crit, DMG_RARESKILL, QUALITIES[quality][1], DMG_PVP,
            DMG_ALL_FINAL, DMG_ALL_FINAL_PVP)


def zones(attrs, *, element='fire', quality='gold', opponent_pvp_red=0.0):
    def a(key):
        return float(attrs.get(key, 0.0))
    _, e_dmg, e_rare, e_crit = ELEMENTS[element]
    dmg_raw = 1 + a(DMG_ALL)
    pvp_raw = 1 + a(DMG_PVP) - opponent_pvp_red
    final_raw = 1 + a(DMG_ALL_FINAL) + a(DMG_ALL_FINAL_PVP)
    result = {
        'atk': (a(ATK_ABS) + a(ATK_ABS_PVP)) * (1 + a(ATK_PCT) + a(ATK_PCT_PVP)),
        'element': 1 + a(e_dmg) + a(e_rare),
        'dmg': max(0.25, dmg_raw),
        'crit': 1 + min(1.0, max(0.0, a(SKILL_CRIT))) * max(0.0, a(SKILL_CRIT_PWR) + a(e_crit)),
        'type': 1 + a(DMG_RARESKILL) + a(QUALITIES[quality][1]),
        'pvp': max(0.5, pvp_raw),
        'final': max(1.0, final_raw),
    }
    result['floors'] = [name for name, raw, low in (('dmg', dmg_raw, .25), ('pvp', pvp_raw, .5),
                                                    ('final', final_raw, 1.0)) if raw < low]
    index = 1.0
    for key, _ in ZONES:
        index *= result[key]
    result['index'] = index
    return result


def _add(target, delta, sign=1.0):
    for key, value in delta.items():
        target[key] = target.get(key, 0.0) + sign * value
    return target


@dataclass
class Prepared:
    raw: dict
    meta: dict

    def scale(self, attrs):
        """原值 → 战斗小数：AttrCfg.parse 为百分比的 ÷10000。"""
        out = {}
        for key, value in (attrs or {}).items():
            attr = int(key)
            out[attr] = out.get(attr, 0.0) + float(value) / (10000 if self.meta.get(str(attr), {}).get('percent') else 1)
        return out

    def face(self, eid):
        return self.raw['faces'][str(eid)]

    def face_attrs(self, eid):
        face = self.face(eid)
        level = min(int(self.raw['slotLevels'].get(str(face['slot']), 0)), int(face['levelLimit']))
        growth = face['growth']
        out = self.scale(growth[level] if 0 <= level < len(growth) else {})
        for entry in face['entries']:
            if entry.get('unlock'):
                _add(out, self.scale({entry['attr']: entry['value']}))
        return out

    def suit_tiers(self, loadout):
        counts = {}
        for eid in loadout.values():
            suit = self.face(eid).get('suit')
            if suit is not None:
                counts[str(suit)] = counts.get(str(suit), 0) + 1
        active = []
        for suit_id, count in counts.items():
            suit = self.raw['suits'].get(suit_id)
            for index, tier in enumerate((suit or {}).get('tiers', ())):
                if count >= int(tier['need']):
                    active.append((suit_id, index))
        return active

    def tier(self, key):
        suit_id, index = key
        return self.raw['suits'][suit_id], self.raw['suits'][suit_id]['tiers'][index]

    def loadout_attrs(self, loadout):
        out = {}
        for eid in loadout.values():
            _add(out, self.face_attrs(eid))
        for key in self.suit_tiers(loadout):
            _add(out, self.scale(self.tier(key)[1]['attrs']))
        return out


def prepare(snapshot):
    return Prepared(snapshot, snapshot.get('attrMeta') or {})


def _loadout(snapshot, plan_id):
    slots = snapshot['plans'].get(str(plan_id)) or {}
    return {int(slot): int(eid) for slot, eid in slots.items() if eid and str(eid) in snapshot['faces']}


def _suit_note(prepared, before, after):
    lost, gained = set(before) - set(after), set(after) - set(before)
    parts = []
    for label, keys in (('失效', lost), ('激活', gained)):
        for key in sorted(keys):
            suit, tier = prepared.tier(key)
            text = f"{suit['name']}{tier['need']}件{label}"
            if tier.get('skillId'):
                text += '（含条件效果，未计入）'
            parts.append(text)
    return '；'.join(parts)


def compare_slots(snapshot, *, plan_id=None, element='fire', quality='gold', opponent_pvp_red=None):
    p = prepare(snapshot)
    use_plan = int(snapshot.get('usePlan') or 0)
    if plan_id is None:
        plan_id = snapshot.get('arenaPlan')
    if plan_id is None:
        plan_id = use_plan
    current = _loadout(snapshot, use_plan)
    target = _loadout(snapshot, plan_id)
    total = p.scale(snapshot['attrs'])
    computed_now = p.loadout_attrs(current)
    module = snapshot.get('moduleEquipment')
    equip_now = p.scale(module) if module is not None else computed_now
    check = sorted(k for k in set(equip_now) | set(computed_now)
                   if abs(equip_now.get(k, 0.0) - computed_now.get(k, 0.0)) > 1e-6)
    non_face = _add(dict(total), equip_now, -1.0)
    base_attrs = _add(dict(non_face), p.loadout_attrs(target))
    opponent = float(base_attrs.get(DMG_PVP_RED, 0.0)) if opponent_pvp_red is None else float(opponent_pvp_red)
    options = {'element': element, 'quality': quality, 'opponent_pvp_red': opponent}
    base = zones(base_attrs, **options)
    relevant = relevant_attrs(element, quality)
    base_tiers = p.suit_tiers(target)
    rows = []
    slots = sorted({int(f['slot']) for f in snapshot['faces'].values()} | set(target))
    for slot in slots:
        current_eid = target.get(slot)
        candidates = []
        for face in snapshot['faces'].values():
            eid = int(face['eid'])
            if int(face['slot']) != slot or eid == current_eid:
                continue
            loadout = dict(target)
            loadout[slot] = eid
            attrs = _add(dict(non_face), p.loadout_attrs(loadout))
            z = zones(attrs, **options)
            changes = {k: attrs.get(k, 0.0) - base_attrs.get(k, 0.0) for k in relevant
                       if abs(attrs.get(k, 0.0) - base_attrs.get(k, 0.0)) > EPS}
            burn = attrs.get(DMG_BURN, 0.0) - base_attrs.get(DMG_BURN, 0.0)
            candidates.append({'face': face, 'attrs': attrs, 'zones': z, 'changes': changes,
                               'delta': z['index'] / base['index'] - 1 if base['index'] else 0.0,
                               'suitNote': _suit_note(p, base_tiers, p.suit_tiers(loadout)),
                               'note': f'灼烧增伤{burn * 100:+.2f}%（未计入）' if abs(burn) > EPS else ''})
        candidates.sort(key=lambda c: c['delta'], reverse=True)
        rows.append({'slot': slot, 'slotName': snapshot.get('slotNames', {}).get(str(slot), f'{slot}号位'),
                     'current': p.face(current_eid) if current_eid else None, 'candidates': candidates})
    return {'planId': int(plan_id), 'base': base, 'baseAttrs': base_attrs, 'opponentPvpRed': opponent,
            'check': check, 'rows': rows}


# ── 手动模式 ── key: (名称, 属性ID 或元素/品质占位, 是否百分比)
MANUAL_FIELDS = (
    ('atk_abs', '基础攻击', ATK_ABS, False), ('atk_pct', '攻击%', ATK_PCT, True),
    ('atk_abs_pvp', 'PVP基础攻击', ATK_ABS_PVP, False), ('atk_pct_pvp', 'PVP攻击%', ATK_PCT_PVP, True),
    ('element_dmg', '元素增伤', 'element_dmg', True), ('element_rare', '天书元素增伤', 'element_rare', True),
    ('dmg_all', '全增伤', DMG_ALL, True), ('skill_crit', '技能暴击率', SKILL_CRIT, True),
    ('skill_crit_pwr', '技能暴击伤害', SKILL_CRIT_PWR, True), ('element_crit_pwr', '元素技暴伤', 'element_crit', True),
    ('rareskill', '天书增伤', DMG_RARESKILL, True), ('quality_rareskill', '品质天书增伤', 'quality', True),
    ('dmg_pvp', 'PVP增伤', DMG_PVP, True), ('dmg_pvp_red', 'PVP减免', DMG_PVP_RED, True),
    ('final', '最终增伤', DMG_ALL_FINAL, True), ('final_pvp', 'PVP最终增伤', DMG_ALL_FINAL_PVP, True),
)
_FIELD = {key: (attr, percent) for key, _, attr, percent in MANUAL_FIELDS}


def manual_attrs(values, element='fire', quality='gold'):
    """手动输入（百分比项按 % 填写）→ 战斗属性。values: dict 或 [(key, value)]。"""
    _, e_dmg, e_rare, e_crit = ELEMENTS[element]
    alias = {'element_dmg': e_dmg, 'element_rare': e_rare, 'element_crit': e_crit, 'quality': QUALITIES[quality][1]}
    out = {}
    for key, value in (values.items() if isinstance(values, dict) else values):
        attr, percent = _FIELD[key]
        attr = alias.get(attr, attr)
        out[attr] = out.get(attr, 0.0) + float(value) / (100 if percent else 1)
    return out


def _product_without_atk(z):
    value = 1.0
    for key, _ in ZONES[1:]:
        value *= z[key]
    return value


def compare_manual(mine, face_a, face_b, *, includes_a=True, element='fire', quality='gold', opponent_pvp_red=None):
    base = manual_attrs(mine, element, quality)
    a = manual_attrs(face_a, element, quality)
    b = manual_attrs(face_b, element, quality)
    if includes_a:
        base = _add(base, a, -1.0)
    opponent = (float(manual_attrs(mine, element, quality).get(DMG_PVP_RED, 0.0)) if opponent_pvp_red is None
                else float(opponent_pvp_red) / 100)
    options = {'element': element, 'quality': quality, 'opponent_pvp_red': opponent}
    za = zones(_add(dict(base), a), **options)
    zb = zones(_add(dict(base), b), **options)
    if za['atk'] == 0 and zb['atk'] == 0:
        # 没填攻击时只比较其余乘区，否则两边指数都是 0
        for z in (za, zb):
            z['index'] = _product_without_atk(z)
    delta = zb['index'] / za['index'] - 1 if za['index'] else 0.0
    better = '相同' if abs(delta) < EPS else ('B' if delta > 0 else 'A')
    return {'a': za, 'b': zb, 'delta': delta, 'better': better, 'opponentPvpRed': opponent}
```


- [ ] **Step 4: 运行确认通过**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add package/plugin_manager/face_mask_model.py tools/test_face_mask.py
git commit -m "脸谱对比：天书伤害乘区与换件计算模型"
```

---

### Task 3: 游戏内只读采集

**Files:**
- Create: `package/plugin_manager/face_mask_runtime.js`
- Test: `tools/test_face_mask.cjs`

- [ ] **Step 1: 写失败测试**

```js
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('package/plugin_manager/face_mask_runtime.js','utf8');

function fixture(){
  const byList=list=>({list,getById:id=>list.find(r=>r.id===id)});
  const suitSkill=[{id:71,suitName:'二郎',suitAttr:new Map([[117,1000]]),skillId:0,desc:'8件：PVP增伤10%'}];
  const suit={id:7,suitName:'二郎',suitSkill:[71],activeNum:[8]};
  const growth=[new Map([[117,0]]),new Map([[117,500]])];
  const cfg={
    EquipmentCfg:byList([{id:1,name:'二郎甲',equipmentType:1,quality:5,star:3,levelLimit:20,LevelGrowthAttr:growth,equipSuit:suit},
                         {id:2,name:'普通甲',equipmentType:1,quality:4,star:0,levelLimit:20,LevelGrowthAttr:[[[104,2000]]],equipSuit:null}]),
    EquipmentEntryCfg:byList([{id:301,name:'PVP增伤',group:117}]),
    EquipmentSuitCfg:byList([suit]),EquipmentSuitSkillCfg:byList(suitSkill),
    AttrCfg:byList([{id:117,name:'PVP增伤',parse:2},{id:104,name:'全增伤',parse:2},{id:2,name:'基础攻击',parse:0}]),
  };
  const bag=new Map([[11,{id:11,configId:1,level:0,entry:[{id:301,value:250,unlock:true}],flag:1}],
                     [12,{id:12,configId:2,level:0,entry:[],flag:0}]]);
  const role={id:42,userInfo:{name:'测试'},
    equipment:{slot:new Map([[1,11]]),bag,plan:new Map([[2,{planName:'斗法',slot:new Map([[1,12]])}]]),usePlan:0,level:new Map([[1,1]])},
    battlePlanConf:new Map([[19,new Map([[4,2]])]]),
    hero:{attribute:{attributes:new Map([[117,3000],[2,1000]]),moduleAttr:new Map([[6,{attributes:new Map([[117,750]])}]])}}};
  const modules={'configs.ts':cfg,'server-data.ts':{ROLE:role}};
  const g={System:{import:async n=>{const name=n.replace('chunks:///_virtual/','');assert.ok(name in modules,name);return modules[name];}}};
  const context={Map,Set,Date,Promise,console,Number,Object,Array,JSON};vm.createContext(context);vm.runInContext(source,context);
  return {read:()=>context.readFaceMask(g),role,cfg};
}

(async()=>{
  const f=fixture();const d=JSON.parse(JSON.stringify(await f.read()));
  assert.equal(d.roleId,'42');assert.equal(d.name,'测试');
  assert.equal(d.usePlan,0);assert.equal(d.arenaPlan,2);assert.equal(d.crossArenaPlan,null);
  assert.deepEqual(d.plans,{'0':{'1':11},'2':{'1':12}});
  assert.equal(d.planNames['2'],'斗法');
  assert.deepEqual(d.attrs,{'2':1000,'117':3000});
  assert.deepEqual(d.moduleEquipment,{'117':750});
  assert.equal(d.attrMeta['117'].percent,true);assert.equal(d.attrMeta['2'].percent,false);
  assert.deepEqual(d.slotLevels,{'1':1});
  assert.deepEqual(d.faces['11'].growth,[{'117':0},{'117':500}]);
  assert.deepEqual(d.faces['12'].growth,[{'104':2000}]);
  assert.deepEqual(d.faces['11'].entries,[{attr:117,value:250,unlock:true,name:'PVP增伤'}]);
  assert.equal(d.faces['11'].suit,7);assert.equal(d.faces['12'].suit,null);
  assert.deepEqual(d.suits['7'].tiers,[{need:8,attrs:{'117':1000},skillId:0,desc:'8件：PVP增伤10%'}]);
  f.role.hero=null;
  await assert.rejects(f.read(),/角色属性未就绪/);
  const empty=fixture();empty.role.equipment=null;
  await assert.rejects(empty.read(),/脸谱数据未就绪/);
  console.log('PASS face mask snapshot: bag, plans, arena conf, slot levels, attrs, module attrs, suits');
})().catch(e=>{console.error(e);process.exitCode=1;});
```

- [ ] **Step 2: 运行确认失败**

Run: `node tools/test_face_mask.cjs`
Expected: FAIL，`ENOENT ... face_mask_runtime.js`

- [ ] **Step 3: 实现**

```js
// 脸谱对比的只读快照：背包脸谱、方案、槽位等级、斗法方案、角色总属性与装备模块属性、相关配置。
// 不发送任何请求，不改动游戏状态；计算全部在插件管理器（face_mask_model.py）完成。
async function readFaceMask(g) {
  const chunk=n=>g.System.import('chunks:///_virtual/'+n);
  const [cfg,{ROLE}]=await Promise.all([chunk('configs.ts'),chunk('server-data.ts')]);
  if(!ROLE || !ROLE.id)throw Error('当前角色尚未就绪');
  const eq=ROLE.equipment;
  if(!eq || !eq.bag || !eq.slot)throw Error('脸谱数据未就绪');
  const attribute=ROLE.hero && ROLE.hero.attribute;
  if(!attribute || !attribute.attributes)throw Error('角色属性未就绪');
  // 属性容器在配置里可能是 Map、[[id,v]]、[Map] 或普通对象，统一成 {id:value}
  const attrMap=v=>{
    const out={};
    const put=(k,x)=>{const n=Number(x);if(Number.isFinite(n))out[String(k)]=(out[String(k)]||0)+n;};
    const visit=x=>{
      if(!x)return;
      if(x instanceof Map){x.forEach((val,k)=>put(k,val));return;}
      if(Array.isArray(x)){
        if(x.length===2 && !Array.isArray(x[0]) && typeof x[0]!=='object')put(x[0],x[1]);
        else x.forEach(visit);
        return;
      }
      if(typeof x==='object'){
        if(x.attributes)return visit(x.attributes);
        Object.entries(x).forEach(([k,val])=>put(k,val));
      }
    };
    visit(v);return out;
  };
  const list=v=>v==null?[]:Array.isArray(v)?v:[v];
  const roleId=String(ROLE.id);
  const plans={'0':{}},planNames={'0':'默认方案'};
  eq.slot.forEach((eid,slot)=>{plans['0'][String(slot)]=Number(eid);});
  if(eq.plan)eq.plan.forEach((p,id)=>{
    plans[String(id)]={};planNames[String(id)]=p && p.planName || '方案'+id;
    if(p && p.slot)p.slot.forEach((eid,slot)=>{plans[String(id)][String(slot)]=Number(eid);});
  });
  const planFor=type=>{
    const conf=ROLE.battlePlanConf && ROLE.battlePlanConf.get(type); // 19 竞技场 / 28 跨服斗法场
    const id=conf && conf.get(4);                                      // PlanType.equipment
    return id==null?null:Number(id);
  };
  const usedAttrs=new Set();
  const faces={},suits={};
  eq.bag.forEach((item,eid)=>{
    const row=cfg.EquipmentCfg.getById(item.configId);
    if(!row)return;
    const growth=list(row.LevelGrowthAttr).map(attrMap);
    growth.forEach(x=>Object.keys(x).forEach(k=>usedAttrs.add(k)));
    const entries=list(item.entry).map(e=>{
      const er=cfg.EquipmentEntryCfg.getById(e.id);
      if(!er)return null;
      usedAttrs.add(String(er.group));
      return {attr:Number(er.group),value:Number(e.value),unlock:!!e.unlock,name:er.name || ''};
    }).filter(Boolean);
    const suit=row.equipSuit && typeof row.equipSuit==='object'?row.equipSuit:
      row.equipSuit?cfg.EquipmentSuitCfg.getById(row.equipSuit):null;
    if(suit && !suits[String(suit.id)]){
      const needs=list(suit.activeNum).map(Number);
      suits[String(suit.id)]={name:suit.suitName || '',tiers:list(suit.suitSkill).map((sid,i)=>{
        const sk=cfg.EquipmentSuitSkillCfg.getById(sid) || {};
        const attrs=attrMap(sk.suitAttr);Object.keys(attrs).forEach(k=>usedAttrs.add(k));
        return {need:needs[i]!=null?needs[i]:needs[needs.length-1],attrs,skillId:Number(sk.skillId) || 0,desc:sk.desc || ''};
      })};
    }
    faces[String(eid)]={eid:Number(eid),cfgId:row.id,name:row.name || '',slot:Number(row.equipmentType),
      quality:Number(row.quality) || 0,star:Number(row.star) || 0,levelLimit:Number(row.levelLimit) || 0,
      suit:suit?Number(suit.id):null,growth,entries};
  });
  const slotLevels={};
  if(eq.level)eq.level.forEach((lv,slot)=>{slotLevels[String(slot)]=Number(lv) || 0;});
  const attrs=attrMap(attribute.attributes);
  const module=attribute.moduleAttr && attribute.moduleAttr.get && attribute.moduleAttr.get(6); // ModuleAttrType.equipment
  const moduleEquipment=module?attrMap(module):null;
  Object.keys(attrs).forEach(k=>usedAttrs.add(k));
  const attrMeta={};
  usedAttrs.forEach(k=>{const r=cfg.AttrCfg.getById(Number(k));attrMeta[k]={name:r && r.name || ('属性'+k),percent:!!r && r.parse===2};});
  if(String(ROLE.id)!==roleId)throw Error('读取过程中角色发生变化');
  return {roleId,name:ROLE.userInfo && ROLE.userInfo.name || '',asOf:Date.now(),attrs,moduleEquipment,attrMeta,
    slotLevels,slotNames:{},usePlan:Number(eq.usePlan) || 0,arenaPlan:planFor(19),crossArenaPlan:planFor(28),
    planNames,plans,faces,suits};
}
```

若 Task 1 显示 `activeNum`/`suitSkill` 或属性容器为其他形状，在 `attrMap` / `tiers` 构造处补分支，并在 `fixture()` 增加对应形状的断言。

- [ ] **Step 4: 运行确认通过**

Run: `node tools/test_face_mask.cjs`
Expected: `PASS face mask snapshot: ...`

- [ ] **Step 5: Commit**

```bash
git add package/plugin_manager/face_mask_runtime.js tools/test_face_mask.cjs
git commit -m "脸谱对比：游戏内只读快照"
```

---

### Task 4: 读取通道（CDP 与抖音静态桥）

**Files:**
- Modify: `package/plugin_manager/transport.py`（`flag_upgrade_read` 之后）
- Modify: `package/plugin_manager/douyin.py:121-122`、`douyin.py:598-599` 附近
- Modify: `package/plugin_manager/douyin_bridge.js:372` 附近
- Modify: `tools/build_exe.py` 的 `RESOURCES`、`KNOWN_PANELS`
- Test: `tools/test_face_mask.py`

- [ ] **Step 1: 写失败测试**（追加到 `tools/test_face_mask.py`）

```python
import asyncio


def test_transport_routes_share_script_and_douyin_rpc():
    from package.plugin_manager.transport import PluginTransport
    from package.plugin_manager.douyin import DouyinTransport
    from pathlib import Path

    async def run():
        cdp = object.__new__(PluginTransport); cdp.connected = True; cdp.context_id = 7
        calls = []

        async def evaluate(expression, context, **kwargs):
            calls.append((expression, context, kwargs)); return {'roleId': 'x'}
        cdp._evaluate = evaluate
        assert await cdp.face_mask_read() == {'roleId': 'x'}
        assert 'return await readFaceMask(globalThis)' in calls[0][0] and calls[0][1] == 7
        cdp.connected = False
        with pytest.raises(RuntimeError, match='尚未连接'):
            await cdp.face_mask_read()
        douyin = object.__new__(DouyinTransport)

        async def rpc(op, args, **kwargs):
            calls.append((op, args, kwargs)); return {'roleId': 'd'}
        douyin._rpc = rpc
        assert await douyin.face_mask_read() == {'roleId': 'd'}
        assert calls[-1][0] == 'face-mask-read'
    asyncio.run(run())
    bridge = Path('package/plugin_manager/douyin_bridge.js').read_text(encoding='utf-8')
    assert "case 'face-mask-read': return staticScripts.faceMaskRead();" in bridge
    douyin_source = Path('package/plugin_manager/douyin.py').read_text(encoding='utf-8')
    assert "face_mask_runtime.js" in douyin_source and 'faceMaskRead' in douyin_source
    build = Path('tools/build_exe.py').read_text(encoding='utf-8')
    assert '"package/plugin_manager/face_mask_runtime.js"' in build and '"face_mask"' in build
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q -k transport`
Expected: FAIL，`AttributeError: ... has no attribute 'face_mask_read'`

- [ ] **Step 3: 实现**

`transport.py`，在 `flag_upgrade_read` 方法之后加：

```python
    async def face_mask_read(self):
        if not self.connected or self.context_id is None:
            raise RuntimeError('游戏尚未连接')
        source = Path(__file__).with_name('face_mask_runtime.js').read_text(encoding='utf-8')
        return await self._evaluate('(async()=>{' + source +
            '\nreturn await readFaceMask(globalThis);})()', self.context_id, timeout_ms=15000)
```

`douyin.py` 静态脚本打包处，紧接 `flagUpgradeRead` 那一行之后：

```python
        face_source=manager.joinpath('face_mask_runtime.js').read_text(encoding='utf-8-sig')
        bundle=bundle[:-1]+',faceMaskRead:async function(){\n'+face_source+'\nreturn await readFaceMask(g);}}'
```

`douyin.py` 中 `flag_upgrade_read` 方法之后：

```python
    async def face_mask_read(self):
        return await self._rpc('face-mask-read', {}, timeout_ms=15000)
```

`douyin_bridge.js` 在 `case 'flag-upgrade-read'` 下一行：

```js
      case 'face-mask-read': return staticScripts.faceMaskRead();
```

`tools/build_exe.py`：`KNOWN_PANELS` 追加 `"face_mask",`；`RESOURCES` 在 flag_upgrade_runtime 之后追加
`("package/plugin_manager/face_mask_runtime.js", "package/plugin_manager"),`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q`
Expected: 9 passed

- [ ] **Step 5: 回归**

Run: `.venv/Scripts/python -m pytest tools/test_flag_upgrade.py tools/test_build_features.py tools/test_build_release.py -q`
Expected: 全部通过（失败若来自既有未提交改动，记录后不在本任务处理）。

- [ ] **Step 6: Commit**

```bash
git add package/plugin_manager/transport.py package/plugin_manager/douyin.py package/plugin_manager/douyin_bridge.js tools/build_exe.py tools/test_face_mask.py
git commit -m "脸谱对比：CDP 与抖音静态桥读取通道"
```

注意：这几个文件里已有用户未提交的改动。提交前用 `git add -p` 只暂存本任务的块。

---

### Task 5: 面板与读取功能

**Files:**
- Create: `package/plugin_manager/face_mask.py`
- Test: `tools/test_face_mask.py`

界面（与 spec 一致）：
- 顶部：`读取当前角色` 按钮、状态行（角色、斗法方案名、读取时间）、`天书元素`（火/水/风/土，默认火）、`天书品质`（金/紫，默认金）。两个页签共用元素与品质。
- 页签「我的斗法脸谱」：
  - 方案选择：竞技场方案（默认）/ 跨服斗法场方案 / 当前使用方案（仅列出存在的）。
  - 对手 PVP 减伤：`QDoubleSpinBox`（%）+「与我一致」勾选（默认勾选，勾选时数值禁用并显示基准值）。
  - 基准行：七个乘区与触底标记；核对行：`check` 非空时显示「脸谱属性核对差异：属性名…（结果仅供参考）」。
  - `QTreeWidget` 列：槽位/脸谱、品质·星·等级、套装、主要变化、天书伤害Δ、备注。槽位为顶层项（当前脸谱），候选为子项，默认每槽只展示前 5 个、末尾「展开全部（N）」项点击后补齐；Δ>0 绿色 ▲、<0 红色 ▼。
  - 选中候选：下方 `QLabel` 显示七个乘区「基准 → 候选」。
- 页签「手动对比」：
  - 左「我的属性」：`MANUAL_FIELDS` 每项一个 `QDoubleSpinBox`（百分比项单位 %）；「从读取结果填入」按钮（用斗法方案基准属性填入，百分比 ×100）；「我的属性已包含脸谱A」勾选（默认勾选）。
  - 中「对手」：PVP 减伤 + 「与我一致」勾选。
  - 右「脸谱A」「脸谱B」：各一个两列 `QTableWidget`（属性下拉 / 数值）+「添加行」「删除行」。
  - 底部结果：更优的脸谱、Δ、两边七个乘区、触底提示。
  - 手动输入保存到 `store.path.with_name('face-mask-manual.json')`，打开面板时恢复；读取结果不落盘。

- [ ] **Step 1: 写失败测试**（追加）

```python
import os
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from package.plugin_manager.store import PluginConfigStore


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def test_panel_renders_slots_and_manual_mode_persists(app, tmp_path):
    from package.plugin_manager.face_mask import FaceMaskPanel
    store = PluginConfigStore(tmp_path / 'plugins.json')
    panel = FaceMaskPanel(store)
    assert not panel.pull.isEnabled()
    panel.set_ready(True)
    assert panel.pull.isEnabled()
    panel.accept(snapshot())
    top = panel.tree.topLevelItem(0)
    assert top.text(0).startswith('1号位') and top.childCount() == 2
    assert top.child(0).text(0) == '普通甲' and top.child(0).text(4).startswith('+')
    assert top.child(1).text(4).startswith('-')
    assert '失效' in top.child(1).text(5)
    panel.mirror.setChecked(False); panel.opponent.setValue(50)
    assert panel.result['opponentPvpRed'] == pytest.approx(0.5)
    panel.manual_fields['dmg_pvp'].setValue(30); panel.manual_fields['dmg_pvp_red'].setValue(20)
    panel.add_face_row('a', 'dmg_pvp', 5); panel.add_face_row('b', 'dmg_all', 8)
    panel.compare_manual()
    assert '脸谱B 更好' in panel.manual_result.text()
    again = FaceMaskPanel(store)
    assert again.manual_fields['dmg_pvp'].value() == 30
    assert again.face_rows('b') == [('dmg_all', 8.0)]
    panel.fill_from_snapshot()
    assert panel.manual_fields['dmg_pvp'].value() == pytest.approx(30.0)
    panel.clear_session()
    assert panel.snapshot is None and panel.tree.topLevelItemCount() == 0 and not panel.pull.isEnabled()


def test_feature_discards_stale_snapshot_and_close_cancels(app, tmp_path):
    from package.plugin_manager.face_mask import FaceMaskFeature, FaceMaskPanel

    async def run():
        panel = FaceMaskPanel(PluginConfigStore(tmp_path / 'plugins.json'))
        state = SimpleNamespace(installed='one', closing=False)
        gate = asyncio.Event()

        class Transport:
            async def face_mask_read(self):
                await gate.wait(); return snapshot()
        feature = FaceMaskFeature(Transport(), state, panel)
        feature.request(); await asyncio.sleep(0)
        state.installed = 'two'; gate.set(); await feature.job
        assert panel.snapshot is None
        gate.clear(); feature.request(); await asyncio.sleep(0)
        await feature.close()
        assert feature.job.cancelled()
    asyncio.run(run())
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q -k "panel or feature"`
Expected: FAIL，`ModuleNotFoundError: ... face_mask`

- [ ] **Step 3: 实现**

```python
"""脸谱对比：读取斗法方案脸谱逐槽比较，或手动比较两件脸谱。只读，不操作游戏。"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QTabWidget, QTableWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import face_mask_model as model

LOG = logging.getLogger('plugin_manager')
TOP_N = 5
ELEMENT_KEYS = ('fire', 'water', 'wind', 'soil')
QUALITY_KEYS = ('gold', 'purple')
PLAN_CHOICES = (('arenaPlan', '竞技场方案'), ('crossArenaPlan', '跨服斗法场方案'), ('usePlan', '当前使用方案'))


def pct(value):
    return f'{value * 100:+.2f}%'


def zone_text(z):
    parts = [f"{label} {z[key]:.4g}" + ('(触底)' if key in z['floors'] else '') for key, label in model.ZONES]
    return ' │ '.join(parts)


class FaceMaskPanel(QWidget):
    requested = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.snapshot = None
        self.result = None
        self._ready = self._busy = False
        self.path = store.path.with_name('face-mask-manual.json')
        layout = QVBoxLayout(self)
        heading = QLabel('脸谱对比'); heading.setObjectName('panelTitle')
        layout.addWidget(heading)
        top = QHBoxLayout()
        self.pull = QPushButton('读取当前角色'); self.pull.setEnabled(False)
        self.pull.clicked.connect(self.requested.emit)
        top.addWidget(self.pull)
        self.element = QComboBox()
        for key in ELEMENT_KEYS:
            self.element.addItem(model.ELEMENTS[key][0], key)
        self.quality = QComboBox()
        for key in QUALITY_KEYS:
            self.quality.addItem(model.QUALITIES[key][0], key)
        top.addWidget(QLabel('天书元素')); top.addWidget(self.element)
        top.addWidget(QLabel('天书品质')); top.addWidget(self.quality)
        top.addStretch()
        layout.addLayout(top)
        self.message = QLabel('连接游戏后点击读取；手动对比无需连接游戏。')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_slots_tab()
        self._build_manual_tab()
        self.element.currentIndexChanged.connect(self.recalculate)
        self.quality.currentIndexChanged.connect(self.recalculate)
        self._load_manual()

    # ── 页签 1 ──
    def _build_slots_tab(self):
        page = QWidget(); v = QVBoxLayout(page)
        row = QHBoxLayout()
        self.plan = QComboBox()
        self.plan.currentIndexChanged.connect(self.recalculate)
        row.addWidget(QLabel('方案')); row.addWidget(self.plan)
        self.mirror = QCheckBox('对手PVP减伤与我一致'); self.mirror.setChecked(True)
        self.opponent = QDoubleSpinBox(); self.opponent.setRange(0, 500); self.opponent.setSuffix('%')
        self.opponent.setDecimals(2); self.opponent.setEnabled(False)
        self.mirror.toggled.connect(lambda on: (self.opponent.setEnabled(not on), self.recalculate()))
        self.opponent.valueChanged.connect(lambda _: None if self.mirror.isChecked() else self.recalculate())
        row.addWidget(self.mirror); row.addWidget(self.opponent); row.addStretch()
        v.addLayout(row)
        self.base_label = QLabel(''); self.base_label.setWordWrap(True)
        self.check_label = QLabel(''); self.check_label.setWordWrap(True)
        v.addWidget(self.base_label); v.addWidget(self.check_label)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['槽位/脸谱', '品质·星·等级', '套装', '主要变化', '天书伤害Δ', '备注'])
        self.tree.itemClicked.connect(self._on_item)
        v.addWidget(self.tree, 1)
        self.detail = QLabel(''); self.detail.setWordWrap(True)
        v.addWidget(self.detail)
        self.tabs.addTab(page, '我的斗法脸谱')

    def set_ready(self, ready):
        self._ready = bool(ready); self._sync()

    def set_busy(self, busy):
        self._busy = bool(busy); self._sync()

    def _sync(self):
        self.pull.setEnabled(self._ready and not self._busy)

    def clear_session(self):
        self.snapshot = self.result = None
        self.tree.clear(); self.base_label.clear(); self.check_label.clear(); self.detail.clear()
        self.plan.blockSignals(True); self.plan.clear(); self.plan.blockSignals(False)
        self._ready = False; self._sync()

    def accept(self, snapshot):
        self.snapshot = snapshot
        self.plan.blockSignals(True); self.plan.clear()
        for key, label in PLAN_CHOICES:
            plan_id = snapshot.get(key)
            if plan_id is not None and str(plan_id) in snapshot['plans']:
                name = snapshot.get('planNames', {}).get(str(plan_id), f'方案{plan_id}')
                self.plan.addItem(f'{label}：{name}', int(plan_id))
        self.plan.blockSignals(False)
        when = datetime.fromtimestamp(snapshot.get('asOf', 0) / 1000).strftime('%H:%M:%S') if snapshot.get('asOf') else ''
        self.message.setText(f"角色 {snapshot.get('name', '')}（{snapshot.get('roleId', '')}）· {when} 读取")
        self.recalculate()

    def options(self):
        return {'element': self.element.currentData() or 'fire', 'quality': self.quality.currentData() or 'gold'}

    def recalculate(self, *_):
        if self.snapshot is None:
            return
        opponent = None if self.mirror.isChecked() else self.opponent.value() / 100
        plan_id = self.plan.currentData()
        self.result = model.compare_slots(self.snapshot, plan_id=plan_id, opponent_pvp_red=opponent, **self.options())
        if self.mirror.isChecked():
            self.opponent.blockSignals(True); self.opponent.setValue(self.result['opponentPvpRed'] * 100)
            self.opponent.blockSignals(False)
        self.base_label.setText('基准：' + zone_text(self.result['base']))
        meta = self.snapshot.get('attrMeta', {})
        self.check_label.setText('' if not self.result['check'] else
            '脸谱属性核对差异：' + '、'.join(meta.get(str(k), {}).get('name', str(k)) for k in self.result['check'])
            + '（与游戏装备模块属性不一致，结果仅供参考）')
        self._render_tree()

    def _face_cells(self, face):
        level = min(int(self.snapshot['slotLevels'].get(str(face['slot']), 0)), int(face['levelLimit']))
        suit = self.snapshot['suits'].get(str(face.get('suit')), {}).get('name', '') if face.get('suit') is not None else ''
        return [face['name'], f"{face['quality']}·{face['star']}星·{level}级", suit]

    def _changes_text(self, changes):
        meta = self.snapshot.get('attrMeta', {})
        items = sorted(changes.items(), key=lambda kv: -abs(kv[1]))[:3]
        return '，'.join(f"{meta.get(str(k), {}).get('name', str(k))}{pct(v) if meta.get(str(k), {}).get('percent') else f'{v:+.0f}'}"
                        for k, v in items)

    def _render_tree(self):
        self.tree.clear()
        for row in self.result['rows']:
            current = row['current']
            top = QTreeWidgetItem([f"{row['slotName']}  当前：{current['name'] if current else '空'}",
                                   *(self._face_cells(current)[1:] if current else ['', '']), '', '基准', ''])
            self.tree.addTopLevelItem(top)
            self._add_candidates(top, row['candidates'], TOP_N)
            top.setExpanded(True)

    def _add_candidates(self, top, candidates, limit):
        for c in candidates[:limit]:
            arrow = ' ▲' if c['delta'] > 0 else ' ▼' if c['delta'] < 0 else ''
            item = QTreeWidgetItem([*self._face_cells(c['face']), self._changes_text(c['changes']),
                                    pct(c['delta']) + arrow,
                                    '；'.join(x for x in (c['suitNote'], c['note']) if x)])
            item.setForeground(4, QColor('#2e7d32' if c['delta'] > 0 else '#c62828' if c['delta'] < 0 else '#000000'))
            item.setData(0, Qt.ItemDataRole.UserRole, c)
            top.addChild(item)
        if len(candidates) > limit:
            more = QTreeWidgetItem([f'展开全部（{len(candidates)}）'])
            more.setData(0, Qt.ItemDataRole.UserRole, ('more', candidates))
            top.addChild(more)

    def _on_item(self, item, _column):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and data[0] == 'more':
            parent = item.parent()
            parent.takeChildren()
            self._add_candidates(parent, data[1], len(data[1]))
            return
        if isinstance(data, dict):
            base = self.result['base']
            self.detail.setText('　'.join(f"{label} {base[key]:.4g}→{data['zones'][key]:.4g}" for key, label in model.ZONES))

    # ── 页签 2 ──
    def _build_manual_tab(self):
        page = QWidget(); grid = QGridLayout(page)
        form = QFormLayout()
        self.manual_fields = {}
        for key, label, _attr, percent in model.MANUAL_FIELDS:
            box = QDoubleSpinBox(); box.setRange(-1e9, 1e9); box.setDecimals(2 if percent else 0)
            if percent:
                box.setSuffix('%')
            box.valueChanged.connect(self._save_manual)
            self.manual_fields[key] = box
            form.addRow(label, box)
        left = QVBoxLayout(); left.addLayout(form)
        self.includes_a = QCheckBox('我的属性已包含脸谱A'); self.includes_a.setChecked(True)
        self.includes_a.toggled.connect(self._save_manual)
        fill = QPushButton('从读取结果填入'); fill.clicked.connect(self.fill_from_snapshot)
        left.addWidget(self.includes_a); left.addWidget(fill)
        grid.addLayout(left, 0, 0)
        middle = QVBoxLayout()
        self.manual_mirror = QCheckBox('对手PVP减伤与我一致'); self.manual_mirror.setChecked(True)
        self.manual_opponent = QDoubleSpinBox(); self.manual_opponent.setRange(0, 500); self.manual_opponent.setSuffix('%')
        self.manual_opponent.setEnabled(False)
        self.manual_mirror.toggled.connect(lambda on: (self.manual_opponent.setEnabled(not on), self._save_manual()))
        self.manual_opponent.valueChanged.connect(self._save_manual)
        middle.addWidget(QLabel('对手')); middle.addWidget(self.manual_mirror); middle.addWidget(self.manual_opponent)
        middle.addStretch()
        grid.addLayout(middle, 0, 1)
        self.face_tables = {}
        for column, side in ((2, 'a'), (3, 'b')):
            box = QVBoxLayout(); box.addWidget(QLabel('脸谱' + side.upper()))
            table = QTableWidget(0, 2); table.setHorizontalHeaderLabels(['属性', '数值'])
            self.face_tables[side] = table
            box.addWidget(table)
            buttons = QHBoxLayout()
            add = QPushButton('添加行'); add.clicked.connect(lambda _=False, s=side: self.add_face_row(s))
            remove = QPushButton('删除行'); remove.clicked.connect(lambda _=False, s=side: self._remove_row(s))
            buttons.addWidget(add); buttons.addWidget(remove); box.addLayout(buttons)
            grid.addLayout(box, 0, column)
        run = QPushButton('比较'); run.clicked.connect(self.compare_manual)
        grid.addWidget(run, 1, 0)
        self.manual_result = QLabel(''); self.manual_result.setWordWrap(True)
        grid.addWidget(self.manual_result, 2, 0, 1, 4)
        self.tabs.addTab(page, '手动对比')

    def add_face_row(self, side, key=None, value=0.0):
        table = self.face_tables[side]
        row = table.rowCount(); table.insertRow(row)
        combo = QComboBox()
        for field, label, _attr, _percent in model.MANUAL_FIELDS:
            combo.addItem(label, field)
        if key:
            combo.setCurrentIndex(combo.findData(key))
        spin = QDoubleSpinBox(); spin.setRange(-1e9, 1e9); spin.setDecimals(2); spin.setValue(float(value))
        combo.currentIndexChanged.connect(self._save_manual); spin.valueChanged.connect(self._save_manual)
        table.setCellWidget(row, 0, combo); table.setCellWidget(row, 1, spin)
        self._save_manual()

    def _remove_row(self, side):
        table = self.face_tables[side]
        if table.rowCount():
            table.removeRow(table.currentRow() if table.currentRow() >= 0 else table.rowCount() - 1)
            self._save_manual()

    def face_rows(self, side):
        table = self.face_tables[side]
        return [(table.cellWidget(r, 0).currentData(), table.cellWidget(r, 1).value()) for r in range(table.rowCount())]

    def fill_from_snapshot(self):
        if not self.result:
            self.message.setText('请先读取当前角色'); return
        attrs = self.result['baseAttrs']
        element, quality = self.options()['element'], self.options()['quality']
        _, e_dmg, e_rare, e_crit = model.ELEMENTS[element]
        alias = {'element_dmg': e_dmg, 'element_rare': e_rare, 'element_crit': e_crit, 'quality': model.QUALITIES[quality][1]}
        for key, _label, attr, percent in model.MANUAL_FIELDS:
            value = attrs.get(alias.get(attr, attr), 0.0)
            self.manual_fields[key].setValue(value * 100 if percent else value)

    def compare_manual(self):
        mine = {key: box.value() for key, box in self.manual_fields.items()}
        opponent = None if self.manual_mirror.isChecked() else self.manual_opponent.value()
        r = model.compare_manual(mine, self.face_rows('a'), self.face_rows('b'), includes_a=self.includes_a.isChecked(),
                                 opponent_pvp_red=opponent, **self.options())
        verdict = '两件相同' if r['better'] == '相同' else f"脸谱{r['better']} 更好"
        floors = sorted(set(r['a']['floors']) | set(r['b']['floors']))
        self.manual_result.setText(
            f"{verdict}：B 相对 A {pct(r['delta'])}\nA：{zone_text(r['a'])}\nB：{zone_text(r['b'])}"
            + (f"\n触底：{'、'.join(dict(model.ZONES)[k] for k in floors)}，该区增益无效" if floors else ''))

    def _save_manual(self, *_):
        if getattr(self, '_loading', False):
            return
        data = {'fields': {k: b.value() for k, b in self.manual_fields.items()},
                'includes_a': self.includes_a.isChecked(), 'mirror': self.manual_mirror.isChecked(),
                'opponent': self.manual_opponent.value(),
                'a': self.face_rows('a') if hasattr(self, 'face_tables') else [],
                'b': self.face_rows('b') if hasattr(self, 'face_tables') else []}
        try:
            self.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        except OSError:
            LOG.warning('保存脸谱对比手动输入失败', exc_info=True)

    def _load_manual(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        self._loading = True
        try:
            for key, value in (data.get('fields') or {}).items():
                if key in self.manual_fields:
                    self.manual_fields[key].setValue(float(value))
            self.includes_a.setChecked(bool(data.get('includes_a', True)))
            self.manual_mirror.setChecked(bool(data.get('mirror', True)))
            self.manual_opponent.setValue(float(data.get('opponent', 0)))
            for side in ('a', 'b'):
                for key, value in data.get(side) or []:
                    if key in dict((f[0], 1) for f in model.MANUAL_FIELDS):
                        self.add_face_row(side, key, value)
        finally:
            self._loading = False


class FaceMaskFeature:
    def __init__(self, transport, state, panel):
        self.transport, self.state, self.panel = transport, state, panel
        self.job = None
        self.generation = 0
        panel.requested.connect(self.request)

    def request(self):
        if self.state.closing or not self.state.installed:
            self.panel.message.setText('请先连接游戏并完成挂载')
            return
        if self.job and not self.job.done():
            return
        self.generation += 1
        self.job = asyncio.create_task(self.read(self.state.installed, self.generation))

    async def read(self, session, generation):
        self.panel.set_busy(True)
        self.panel.message.setText('正在读取脸谱背包、方案与角色属性…')
        try:
            data = await self.transport.face_mask_read()
            if self.state.closing or self.state.installed != session or self.generation != generation:
                return
            self.panel.accept(data)
        except Exception as exc:
            LOG.exception('读取脸谱对比数据失败')
            if self.state.installed == session and self.generation == generation:
                self.panel.message.setText(f'读取失败：{exc}')
        finally:
            self.panel.set_busy(False)

    async def close(self):
        self.generation += 1
        if self.job and not self.job.done():
            self.job.cancel()
        if self.job:
            await asyncio.gather(self.job, return_exceptions=True)
```

- [ ] **Step 4: 运行确认通过**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add package/plugin_manager/face_mask.py tools/test_face_mask.py
git commit -m "脸谱对比：面板（逐槽对比、手动对比）与读取功能"
```

---

### Task 6: 接入插件管理器

**Files:**
- Modify: `package/plugin_manager/window.py`（import、`_add_page`、节点标题表、`reset_session`）
- Modify: `package/plugin_manager/runtime.py`（构造、readers_ready、close）
- Test: `tools/test_face_mask.py`

- [ ] **Step 1: 写失败测试**（追加）

```python
def test_window_has_root_face_mask_node(app, tmp_path):
    from package.plugin_manager.window import PluginWindow
    window = PluginWindow(PluginConfigStore(tmp_path / 'plugins.json'))
    assert window.items['face_mask'].parent() is None
    assert window.items['face_mask'].text(0) == '脸谱对比'
    window.pages['face_mask'].set_ready(True)
    window.reset_session()
    assert not window.pages['face_mask'].pull.isEnabled()
    window.close(); window.deleteLater(); app.processEvents()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py -q -k window`
Expected: FAIL，`KeyError: 'face_mask'`

- [ ] **Step 3: 实现**

`window.py`：
- import 区加 `from .face_mask import FaceMaskPanel`。
- `self._add_page("flag_upgrade", FlagUpgradePanel(self.store))` 之后加 `self._add_page("face_mask", FaceMaskPanel(self.store))`。
- 节点标题元组里 `("flag_upgrade", "战旗升级"),` 之后加 `("face_mask", "脸谱对比"),`。
- `reset_session` 中 `self.pages['flag_upgrade'].clear_session()` 之后加 `self.pages['face_mask'].clear_session()`。

`runtime.py`：
- `self.flag_upgrade = FlagUpgradeFeature(...)` 之后：

```python
        from .face_mask import FaceMaskFeature
        self.face_mask = FaceMaskFeature(self.transport, self.state, window.pages['face_mask'])
```

- `self.window.pages['flag_upgrade'].set_ready(readers_ready)` 之后加 `self.window.pages['face_mask'].set_ready(readers_ready)`。
- 关闭流程 `await self.flag_upgrade.close()` 之后加 `await self.face_mask.close()`。

- [ ] **Step 4: 运行确认通过并回归**

Run: `.venv/Scripts/python -m pytest tools/test_face_mask.py tools/test_flag_upgrade.py tools/test_plugin_runtime.py tools/test_plugin_features.py -q`
Expected: 新增测试全过；其余结果与改动前一致（先在改动前跑一次记录基线）。

- [ ] **Step 5: Commit**（`git add -p` 只暂存本任务的块）

```bash
git add -p package/plugin_manager/window.py package/plugin_manager/runtime.py
git add tools/test_face_mask.py
git commit -m "脸谱对比：接入插件管理器节点"
```

---

### Task 7: 实机验证与文档

- [ ] **Step 1: 实机读取**

启动插件管理器（`python plugin_main.py`），连接抖音游戏到大厅，打开「脸谱对比」，点击「读取当前角色」。核对：
1. 状态行显示角色与时间；方案下拉含「竞技场方案」。
2. 核对行为空（若不为空，记录差异属性并回到 Task 3 检查词条 `unlock` 与套装形状）。
3. 基准 PVP 区 = 1 + 我的 PVP增伤 − 我的 PVP减免，与游戏属性面板数值手算一致。
4. 任选一个候选，在游戏里实际换上后重新读取：新的基准指数 / 旧基准指数 − 1 应等于之前显示的 Δ（误差 < 0.1%），然后换回。

- [ ] **Step 2: 手动对比**

在「手动对比」点「从读取结果填入」，A 填当前某槽脸谱属性、B 填候选属性，结论与页签 1 同槽 Δ 方向一致。

- [ ] **Step 3: 回填文档并提交**

在 spec 末尾新增「实测记录（日期）」小节：Task 1 形状结论、Step 1 第 4 项的误差。

```bash
git add docs/superpowers/specs/2026-12-12-face-mask-compare-design.md
git commit -m "脸谱对比：回填实测记录"
```