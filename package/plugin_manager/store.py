"""独立插件配置存储：仅保存配置，不保存任务进度、玩家快照或连接状态。"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from package.daily_tasks.config import parse_config
from package.daily_tasks.pet_hatch import VALID_EGG_IDS
from package.daily_tasks.pet_fodder import DEFAULT_PAD_STREAK, PAD_STREAK_MAX

from .feature_flags import AUCTION_TASKS, task_enabled
from .battle_assist import default_battle_assist, validate_battle_assist
from .paths import default_config_path
from .polling_controls import DEFAULTS as POLLING_DEFAULTS
from .voice_config import default_voice, validate_voice

SECONDS_MAX = 604800
PRIORITY_MAX = 1000000
BLOODMOON_POWER_MAX = 9007199254740991  # JavaScript safe integer; independent from task priorities.
ACTIVITY_AVERAGE_DROP_MAX = 2147483647  # QSpinBox integer range.
RATIO_MIN = 0.01

# 构建期开关关掉的任务不进配置（见 default_config）。
TASK_IDS = ("energy", "offline_reward", "sanshi_tombs", "artifact_tombs",
            "sanshi_raid", "artifact_raid", "sanshi_fill", "artifact_fill", "arena", "free_summon", "pet_hatch", "pet_fodder",
            "routine_market", "routine_fixed", "routine_legion", "boss_daily", "pve_daily", *AUCTION_TASKS)


def _check_seconds(value, label):
    if value > SECONDS_MAX or abs(value - round(value, 3)) > 1e-12:
        raise ValueError(f"{label} 只支持0.001至{SECONDS_MAX}秒，最多三位小数")


def default_config() -> dict:
    # 默认值属于独立GUI，不读取旧CLI的可变配置或运行记录。
    tasks = {}
    for kind, title in (("sanshi", "三尸"), ("artifact", "法器")):
        for action, name, priority, timeout, params in (
            ("tombs", "墓藏收取与重开", 20, 60, {"recruit": True}),
            # 三尸门槛16；法器普遍攒不满，10棺就可以盗。
            ("raid", "盗掠扫描", 50, 180, {"minimum_tombs": 16 if kind == "sanshi" else 10,
                                        "rescan_seconds": 60, "skip_failed_players": True}),
            ("fill", "填土扫描", 60, 60, {}),
        ):
            tasks[f"{kind}_{action}"] = {"name": title + name, "enabled": False, "priority": priority,
                                        "timeout_seconds": timeout, "retry_seconds": 60,
                                        "schedule": {"kind": "interval", "interval_seconds": 60}, "params": params}
    tasks["energy"] = {
        "name": "体力检查与扫荡", "enabled": False, "priority": 30, "timeout_seconds": 120, "retry_seconds": 60,
        "schedule": {"kind": "interval", "interval_seconds": 60},
        "params": {"trigger_ratio": 0.9, "spend_mode": "all_available", "sanshi_plan_scope": "existing",
                   "artifact_plan_scope": "existing", "formation_eye_name": "双子僵尸", "restore_original": True,
                   "energy_recover_seconds": 420},
    }
    tasks["offline_reward"] = {
        "name": "每小时领取挂机收益", "enabled": False, "priority": 40, "timeout_seconds": 60, "retry_seconds": 60,
        # 一小时内挂机时长不会变够，没必要每分钟跑一趟。
        "schedule": {"kind": "interval", "interval_seconds": 3600},
        "params": {"claim_interval_seconds": 3600, "restore_original": True},
    }
    tasks["arena"] = {
        "name": "最后两分钟斗法", "enabled": False, "priority": 10, "timeout_seconds": 30, "retry_seconds": 5,
        "schedule": {"kind": "daily_window", "start": "22:28", "end": "22:30", "interval_seconds": 1},
        "params": {"excluded_player_ids": [], "continuous": True, "skip_battle": True},
    }
    tasks['free_summon'] = {
        'name': '8小时免费召唤', 'enabled': False, 'priority': 35, 'timeout_seconds': 180, 'retry_seconds': 300,
        'schedule': {'kind': 'interval', 'interval_seconds': 60}, 'params': {},
    }
    tasks['pet_hatch'] = {
        'name': '阴契自动解封', 'enabled': False, 'priority': 36, 'timeout_seconds': 120, 'retry_seconds': 60,
        'schedule': {'kind': 'interval', 'interval_seconds': 60}, 'params': {'item_ids': []},
    }
    tasks['pet_fodder'] = {
        'name': '狗粮自动合成', 'enabled': False, 'priority': 37, 'timeout_seconds': 3600, 'retry_seconds': 60,
        'schedule': {'kind': 'interval', 'interval_seconds': 300}, 'params': {'pad_streak': DEFAULT_PAD_STREAK},
    }
    # 日常扩展节点：黄泉集市、固定玩法、阴司日常。默认关闭，勾选后按当天缓存跳过已完成项。
    tasks["routine_market"] = {
        "name": "黄泉集市", "enabled": False, "priority": 15, "timeout_seconds": 1800, "retry_seconds": 900,
        "schedule": {"kind": "interval", "interval_seconds": 1800},
        "params": {"market_items": [], "market_refresh": True, "gold_reserve": 8000},
    }
    tasks["routine_fixed"] = {
        "name": "固定玩法", "enabled": False, "priority": 16, "timeout_seconds": 1800, "retry_seconds": 900,
        "schedule": {"kind": "interval", "interval_seconds": 1800},
        "params": {"gold_reserve": 8000, "tomb_paid_sanshi": 0, "tomb_paid_artifact": 0},
    }
    tasks["boss_daily"] = {
        "name": "首领对战", "enabled": False, "priority": 18, "timeout_seconds": 480, "retry_seconds": 600,
        "schedule": {"kind": "interval", "interval_seconds": 1800},
        "params": {"ship": True, "spider": True, "dragon": True, "loadouts": {}},
    }
    tasks["pve_daily"] = {
        "name": "堵门玩法", "enabled": False, "priority": 19, "timeout_seconds": 1080, "retry_seconds": 600,
        "schedule": {"kind": "interval", "interval_seconds": 1800},
        "params": {"legion": True, "abyss": True, "zhongkui": True, "abyss_paid_sweeps": 0, "gold_reserve": 8000},
    }
    tasks["routine_legion"] = {
        "name": "阴司日常", "enabled": False, "priority": 17, "timeout_seconds": 1800, "retry_seconds": 900,
        "schedule": {"kind": "interval", "interval_seconds": 600},
        "params": {},
    }
    for key, name in zip(AUCTION_TASKS, ('鬼门关拍卖准备', '酆都拍卖准备')):
        tasks[key] = {
            'name': name, 'enabled': False, 'priority': 5, 'timeout_seconds': 15, 'retry_seconds': 2,
            'schedule': {'kind': 'interval', 'interval_seconds': 1}, 'params': {},
        }
    # 构建期关掉的任务不进默认配置，玩家也就无从打开。
    tasks = {key: value for key, value in tasks.items() if task_enabled(key)}
    daily = {"version": 1, "enabled": False, "timezone": "Asia/Shanghai", "poll_seconds": 1,
             "summary_interval_seconds": 3600, "tasks": tasks}
    return {"version": 1, "daily": daily, "player": {"enabled": False},
            "ui": {**POLLING_DEFAULTS, "delay_ms": 500, "game_overlays": True, "wechat_reconnect": False, "reconnect_seconds": 300, "keep_awake_on_ac": False, "legion_scan_auto_start": False, "activity_average_drop": 0, "activity_include_former_members": False, "gold_reserve": 8000},
            "treasure": {"enabled": False, "auto_dump": False, "overlay": False, "refresh_seconds": 30},
            "damage": {"enabled": False, "auto_csv": True}, "auction": _auction_config({}),
            # 三尸自动合成：kind 1贪 2嗔 3痴；expected_rate 是报告里理论曲线的默认成功率（百分数）。
            "desire": {"kind": 1, "start_quality": 1, "max_material_quality": 4,
                       "fail_limits": {"1": 4, "2": 4, "3": 4, "4": 4},
                       "max_attempts": 200, "success_after_failures": 20, "expected_rate": 30.0},
            "battle_assist": default_battle_assist(), "voice": default_voice(),
            "bloodmoon": {"enabled": False, "profile": "semi", "power_role": "", "power_limits": {},
                          "farm": {"enabled": False, "march": False, "interval_seconds": 0,
                                   "escape": False, "reserve_ms": 1000, "mark": True},
                          "flag_probe": {"refresh_seconds": 5, "top_members": 3},
                          "speed_up": {"enabled": False, "max_times": 0,
                                       "safety_margin_seconds": 0, "poll_seconds": 2, "interval_seconds": 0},
                          "attack": {"enabled": False, "power_ratio": 100, "power_limit": 0,
                                     "max_battles": 0, "wait_seconds": 0, "lowest_power_first": False,
                                     # 提前量默认开启并按服务器回执校准落地延迟；lead_ms 为无样本时的落地延迟。
                                     # 目标胜率（%）：按胜率模型挑人；0 = 旧规则（只打本体战力低于自己的）。
                                     "win_rate": 95,
                                     "lead_ms": 200, "dynamic_lead": False, "interval_ms": 200, "mode": "predictive",
                                     "calibrate": True, "shot_gap_ms": 0, "barrier_arrival_ms": 0,
                                     "barrier_battle_ms": 0, "barrier_guard_ms": 10,
                                     # 按挑战记录自动校准门槛。
                                     "auto_tune": True,
                                     # 先双发试验，再按第一发受理率改为早单发或晚单发。
                                     "adaptive_shots": True,
                                     # 时机默认值的版本：旧配置没有这个字段，读取时把旧默认值换成新的，只换一次。
                                     "timing_rev": 1},
                          # 阴司关系：legions 按阴司 ID 存 enemy/neutral/ally；友方刨地战力线单位为万。
                          # 全自动：寻敌、避战、自动复活；复活丹上限按战场计（手动吃的也算）。
                          "auto": {"seek": True, "avoid": True, "revive": True, "pill_limit": 10,
                                   "min_energy": 30, "low_energy": "rebirth",
                                   # 自动强攻：强敌不超过 storm_threats 个、能打过的至少 storm_kills 个才去。
                                   # 全自动自己的加速开关，与半自动的 speed_up 互不影响。
                                   "speed": True,
                                   "storm": True, "storm_threats": 2, "storm_kills": 4},
                          # legions、order 只对 legions_day（北京日期）当天那场有效，对手每场都会变。
                          # order：用户拖出来的攻打顺序（敌对、中立阴司 ID，先打的在前）；空 = 自动排序。
                          "relations": {"legions": {}, "order": [], "legions_day": "", "default": "enemy", "priority": "weighted",
                                        "neutral_weight": 50, "ally_threat": False, "ally_farm_line_wan": 0,
                                        "ally_farm_rule": "digging", "ally_cover": True},
                          "stealth_mark": {"enabled": False}, "voice_assist": {"enabled": False},
                          # 默认关闭：悬浮窗显示换鬼仆按钮，并记录每局血量与实际鬼仆（当前血量始终显示）。
                          "hp_forecast": {"enabled": False},
                          # 整场录制只读游戏收到的数据，独立于血月总开关。
                          "recording": {"enabled": False}}}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON重复字段：{key}")
        result[key] = value
    return result


def _theater_plan(raw):
    """酆都目录计划：所选战场段位/魂魄档位 + 游戏配置缓存（段位、各档拍品、拍品名价）。"""
    def ints(value):
        return isinstance(value, list) and all(type(v) is int and v > 0 for v in value)

    def number(value, low):
        return type(value) is int and value >= low

    raw = {} if raw is None else raw
    if not isinstance(raw, dict) or set(raw) - {'level', 'points', 'my_level', 'my_points', 'levels', 'items'}:
        raise ValueError('酆都目录计划字段无效')
    plan = {'level': raw.get('level', 0), 'points': raw.get('points', -1), 'my_level': raw.get('my_level', 0),
            'my_points': raw.get('my_points', -1), 'levels': raw.get('levels', []), 'items': raw.get('items', {})}
    if not (number(plan['level'], 0) and number(plan['points'], -1) and number(plan['my_level'], 0) and number(plan['my_points'], -1)):
        raise ValueError('酆都战场段位或魂魄档位无效')
    levels = plan['levels']
    if not isinstance(levels, list) or any(
        not isinstance(level, dict) or set(level) != {'id', 'name', 'lots', 'tiers'} or not number(level['id'], 1)
        or not isinstance(level['name'], str) or not ints(level['lots']) or not isinstance(level['tiers'], list)
        or any(not isinstance(tier, dict) or set(tier) != {'num', 'lots'} or not number(tier['num'], 0) or not ints(tier['lots'])
               for tier in level['tiers'])
        for level in levels
    ):
        raise ValueError('酆都战场段位配置无效')
    items = plan['items']
    if not isinstance(items, dict) or any(
        not re.fullmatch(r'[1-9][0-9]*', key) or not isinstance(item, dict) or set(item) != {'name', 'price'}
        or not isinstance(item['name'], str) or not isinstance(item['price'], str)
        for key, item in items.items()
    ):
        raise ValueError('酆都拍品配置无效')
    return copy.deepcopy(plan)


def _auction_config(raw):
    if not isinstance(raw, dict) or set(raw) - {'war', 'theater'}:
        raise ValueError('拍卖配置只接受鬼门关和酆都')

    def valid_key(key):
        return isinstance(key, str) and re.fullmatch(r'[1-9][0-9]*:[0-9]+', key)

    result = {}
    for kind in ('war', 'theater'):
        value = raw.get(kind, {})
        if not isinstance(value, dict) or set(value) - {'selected', 'catalog', *(('plan',) if kind == 'theater' else ())}:
            raise ValueError('拍卖配置只接受商品目录与预选')
        selected = value.get('selected', [])
        catalog = value.get('catalog', {})
        if not isinstance(selected, list) or not all(map(valid_key, selected)) or len(selected) != len(set(selected)):
            raise ValueError('预选须为有效且不重复的商品')
        if not isinstance(catalog, dict) or any(
            not valid_key(key) or not isinstance(item, dict) or set(item) != {'name', 'price'}
            or not isinstance(item['name'], str) or not isinstance(item['price'], str)
            for key, item in catalog.items()
        ):
            raise ValueError('拍卖目录须包含有效的商品名称与价格')
        result[kind] = {'selected': list(selected), 'catalog': copy.deepcopy(catalog)}
        if kind == 'theater':
            result[kind]['plan'] = _theater_plan(value.get('plan'))
    return result


def _build_daily_tasks(raw_tasks) -> dict:
    """按本次构建的开关裁出任务表：没打包的丢掉，缺的用默认值补上。

    构建期关掉的任务不进默认配置（玩家也就无从打开），所以校验不能按「九个任务」
    硬卡——否则任何关掉过任务的产物，在没写过配置的机器上都会因为默认配置少了
    任务而加载失败。反过来，从完整版换到精简版时老配置里多出来的任务也不该把
    整份配置判死。认不到的任务 id 仍然拒绝。
    """
    tasks = raw_tasks if isinstance(raw_tasks, dict) else {}
    unknown = set(tasks) - set(TASK_IDS)
    if unknown:
        raise ValueError(f"插件GUI配置含未知任务：{'、'.join(sorted(unknown))}")
    defaults = default_config()["daily"]["tasks"]
    return {
        task_id: copy.deepcopy(tasks.get(task_id, defaults[task_id]))
        for task_id in TASK_IDS
        if task_enabled(task_id)
    }


BOSS_LOADOUT_KEYS = ("eye", "links", "sanshi", "artifact", "temper", "artifact_desire", "zijin")


def validate_boss_params(params: dict) -> None:
    """首领对战：三个首领开关，加按角色保存的出战配置（None 表示该项不检查）。"""
    if not {'ship', 'spider', 'dragon'} <= set(params) <= {'ship', 'spider', 'dragon', 'loadouts'} or \
            any(type(params[k]) is not bool for k in ('ship', 'spider', 'dragon')):
        raise ValueError('首领对战配置无效')
    loadouts = params.get('loadouts', {})
    if not isinstance(loadouts, dict):
        raise ValueError('首领出战配置无效')
    optional = lambda v: v is None or (type(v) is int and v >= 0)
    for role, loadout in loadouts.items():
        if not (isinstance(role, str) and role.isdigit()) or not isinstance(loadout, dict) or \
                set(loadout) - {*BOSS_LOADOUT_KEYS, 'name'}:
            raise ValueError('首领出战配置无效')
        links = loadout.get('links', [])
        if not all(optional(loadout.get(k)) for k in ('eye', 'sanshi', 'artifact', 'temper', 'artifact_desire')) or \
                not isinstance(links, list) or len(links) > 3 or not all(optional(v) for v in links) or \
                type(loadout.get('zijin', True)) is not bool or not isinstance(loadout.get('name', ''), str):
            raise ValueError('首领出战配置无效')


def validate_config(raw: dict) -> dict:
    if not isinstance(raw, dict) or not {"version", "daily", "player"}.issubset(raw) or set(raw) - {"version", "daily", "player", "ui", "treasure", "damage", "desire", "bloodmoon", "battle_assist", "voice", "auction"}:
        raise ValueError("插件配置含未知字段")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("插件配置 version 必须是1")
    raw_daily = raw["daily"]
    if isinstance(raw_daily, dict):
        raw_daily = dict(raw_daily)
        raw_daily["tasks"] = _build_daily_tasks(raw_daily.get("tasks"))
    daily = parse_config(raw_daily)
    for task_id, task in daily.tasks.items():
        if task_id == 'boss_daily':
            validate_boss_params(task.params)
        if task_id == 'pve_daily':
            switches = {'legion', 'abyss', 'zhongkui'}
            if not switches <= set(task.params) <= switches | {'abyss_paid_sweeps', 'gold_reserve'} or \
                    any(type(task.params[k]) is not bool for k in switches):
                raise ValueError('堵门玩法只接受鬼门关、诡道深渊、钟馗伏魔三个开关和扫荡设置')
            paid = task.params.get('abyss_paid_sweeps', 0)
            reserve = task.params.get('gold_reserve', 8000)
            if type(paid) is not int or not 0 <= paid <= 3:
                raise ValueError('金币扫荡次数必须是0至3的整数')
            if type(reserve) is not int or not 0 <= reserve <= 999999999:
                raise ValueError('黄金保留线必须是0至999999999的整数')
        if task_id == 'pet_hatch':
            ids = task.params.get('item_ids', [])
            if (set(task.params) - {'item_ids'} or not isinstance(ids, list) or
                    any(type(x) is not int or x not in VALID_EGG_IDS for x in ids) or len(ids) != len(set(ids))):
                raise ValueError('阴契请选择有效种类，可多选且不可重复')
        if task_id == 'free_summon' and task.params:
            raise ValueError('免费召唤不接受付费或额外参数')
        if task_id == 'pet_fodder':
            streak = task.params.get('pad_streak', DEFAULT_PAD_STREAK)
            if set(task.params) - {'pad_streak'}:
                raise ValueError('狗粮合成仅处理畜生道、饿鬼道和人道，只接受垫子次数参数')
            if type(streak) is not int or not 0 <= streak <= PAD_STREAK_MAX:
                raise ValueError(f'垫子次数必须是0至{PAD_STREAK_MAX}的整数（0表示不暂停）')
        kind = "daily_window" if task_id == "arena" else "interval"
        if task.schedule.kind != kind:
            raise ValueError(f"{task_id} 必须使用{kind}调度")
        if task.priority > PRIORITY_MAX:
            raise ValueError(f"{task_id}.priority 不得超过{PRIORITY_MAX}")
        for label, value in (("interval_seconds", task.schedule.interval_seconds), ("timeout_seconds", task.timeout_seconds), ("retry_seconds", task.retry_seconds)):
            _check_seconds(value, task_id + "." + label)
        for label in ("rescan_seconds", "claim_interval_seconds"):
            if label in task.params:
                _check_seconds(task.params[label], task_id + "." + label)
        if "energy_recover_seconds" in task.params:
            value = task.params["energy_recover_seconds"]
            if type(value) not in (int, float) or isinstance(value, bool) or not 1 <= float(value) <= 3600:
                raise ValueError("体力恢复间隔必须是1至3600秒的数值")
        if "minimum_tombs" in task.params and task.params["minimum_tombs"] > PRIORITY_MAX:
            raise ValueError("minimum_tombs 超出界面支持范围")
        if "trigger_ratio" in task.params:
            ratio = task.params["trigger_ratio"]
            if ratio < RATIO_MIN or abs(ratio - round(ratio, 3)) > 1e-12:
                raise ValueError("体力触发阈值只支持1%至100%，百分数最多一位小数")
    player = raw["player"]
    if not isinstance(player, dict) or set(player) != {"enabled"} or type(player["enabled"]) is not bool:
        raise ValueError("player配置只接受enabled布尔开关")
    ui = raw.get("ui", {"delay_ms": 500})
    if not isinstance(ui, dict) or set(ui) - (set(POLLING_DEFAULTS) | {"delay_ms", "auto_open_game", "game_overlays", "wechat_reconnect", "reconnect_seconds", "keep_awake_on_ac", "wechat_sidebar", "legion_scan_auto_start", "activity_average_drop", "activity_include_former_members", "gold_reserve"}):
        # auto_open_game 已废弃（不再自动打开游戏），老配置里遇到就忽略。
        raise ValueError("ui配置只接受delay_ms/game_overlays")
    ui=dict(ui)
    for key, default in POLLING_DEFAULTS.items():
        ui.setdefault(key, default)
        if type(ui[key]) is not bool:
            raise ValueError(key + ' 必须是布尔开关')
    ui.pop("auto_open_game", None)
    ui.setdefault('activity_average_drop', 0)
    if type(ui['activity_average_drop']) is not int or not 0 <= ui['activity_average_drop'] <= ACTIVITY_AVERAGE_DROP_MAX:
        raise ValueError('血月平均剔除场次须为非负整数，且不超过控件范围')
    # 黄金保留线：低于它就停止一切花黄金的操作；0 表示不限制。
    ui.setdefault('gold_reserve', 8000)
    if type(ui['gold_reserve']) is not int or not 0 <= ui['gold_reserve'] <= 999999999:
        raise ValueError('黄金保留线须为0至999999999的整数')
    ui.setdefault('activity_include_former_members', False)
    if type(ui['activity_include_former_members']) is not bool:
        raise ValueError('血月考核历史成员设置须为布尔开关')
    ui.setdefault('legion_scan_auto_start', False)
    if type(ui['legion_scan_auto_start']) is not bool:
        raise ValueError('区段扫描自动启动须为布尔开关')
    ui.setdefault('keep_awake_on_ac', False)
    if type(ui['keep_awake_on_ac']) is not bool:
        raise ValueError('托管时防熄屏须为布尔开关')
    ui.setdefault('wechat_reconnect', False)
    ui.setdefault('reconnect_seconds', 300)
    ui.pop('wechat_sidebar',None)  # Discard obsolete calibration in older saved settings.
    if type(ui['wechat_reconnect']) is not bool or type(ui['reconnect_seconds']) is not int or not 1 <= ui['reconnect_seconds'] <= 86400:
        raise ValueError('微信顶号重连须为布尔开关，等待时间须为1至86400秒整数')
    # Existing configurations enter the no-custom-overlay diagnostic mode on first upgrade.
    ui.setdefault("game_overlays", False)
    if type(ui["game_overlays"]) is not bool:
        raise ValueError("game_overlays须为布尔开关")
    if type(ui.get("delay_ms")) is not int or not 0 <= ui["delay_ms"] <= 5000:
        raise ValueError("ui配置只接受0至5000毫秒的整数delay_ms")
    treasure = raw.get("treasure", {"enabled": False, "auto_dump": False, "overlay": False, "refresh_seconds": 30})
    if not isinstance(treasure, dict) or set(treasure) != {"enabled", "auto_dump", "overlay", "refresh_seconds"}:
        raise ValueError("treasure配置只接受 enabled/auto_dump/overlay/refresh_seconds")
    for flag in ("enabled", "auto_dump", "overlay"):
        if type(treasure[flag]) is not bool:
            raise ValueError(f"treasure.{flag} 必须是布尔开关")
    seconds = treasure["refresh_seconds"]
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("摸金刷新间隔必须是1至3600秒的整数")
    damage = raw.get("damage", {"enabled": False, "auto_csv": True})
    if not isinstance(damage, dict) or set(damage) != {"enabled", "auto_csv"}:
        raise ValueError("damage配置只接受 enabled/auto_csv")
    for flag in ("enabled", "auto_csv"):
        if type(damage[flag]) is not bool:
            raise ValueError(f"damage.{flag} 必须是布尔开关")
    desire = _validate_desire(raw.get("desire"))
    bloodmoon = _validate_bloodmoon(raw.get("bloodmoon"))
    return {"version": 1, "daily": daily.raw, "player": dict(player), "ui": dict(ui),
            "treasure": dict(treasure), "damage": dict(damage), "desire": desire,
            "bloodmoon": bloodmoon, "battle_assist": validate_battle_assist(raw.get("battle_assist")),
            "voice": validate_voice(raw.get("voice")), "auction": _auction_config(raw.get("auction", {}))}


def _validate_desire(raw) -> dict:
    """三尸自动合成参数：品质档位 1..8，失败上限按品质单独配。"""
    default = default_config()["desire"]
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or set(raw) - set(default):
        raise ValueError("desire配置只接受 kind/start_quality/max_material_quality/fail_limits/max_attempts/success_after_failures/expected_rate")
    merged = copy.deepcopy(default)
    merged.update(copy.deepcopy(raw))
    if type(merged["kind"]) is not int or not 1 <= merged["kind"] <= 6:
        raise ValueError("desire.kind 必须是 1 至 6 的三尸种类")
    for label in ("start_quality", "max_material_quality"):
        value = merged[label]
        if type(value) is not int or not 1 <= value <= 8:
            raise ValueError(f"desire.{label} 必须是1至8的品质档位")
    if merged["start_quality"] > merged["max_material_quality"]:
        raise ValueError("desire.start_quality 不得高于 max_material_quality")
    limits = merged["fail_limits"]
    if not isinstance(limits, dict):
        raise ValueError("desire.fail_limits 必须是「品质: 连续失败上限」的映射")
    cleaned = {}
    for key, value in limits.items():
        quality = int(key)
        if quality < 1 or quality > 8:
            raise ValueError("desire.fail_limits 的品质键必须在1至8之间")
        if type(value) is not int or not 1 <= value <= 99:
            raise ValueError(f"desire.fail_limits[{quality}] 必须是1至99的整数")
        cleaned[str(quality)] = value
    merged["fail_limits"] = cleaned
    if type(merged["max_attempts"]) is not int or not 1 <= merged["max_attempts"] <= 5000:
        raise ValueError("desire.max_attempts 必须是1至5000的整数（单批次保险丝）")
    threshold = merged["success_after_failures"]
    if type(threshold) is not int or not 0 <= threshold <= 5000:
        raise ValueError("desire.success_after_failures 必须是0至5000的整数，0关闭检测")
    rate = merged["expected_rate"]
    if type(rate) not in (int, float) or isinstance(rate, bool) or not 0.1 <= float(rate) <= 100:
        raise ValueError("desire.expected_rate 必须是0.1至100的百分数")
    merged["expected_rate"] = float(rate)
    return merged


def beijing_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def active_relations(relations: dict) -> dict:
    """下发给游戏和显示用的阴司关系：过了当天，按阴司设置的关系和攻打顺序不再生效；其余规则照旧。"""
    result = dict(relations or {})
    day = result.pop("legions_day", "")
    current = day in ("", beijing_today())
    result["legions"] = dict(result.get("legions") or {}) if current else {}
    result["order"] = list(result.get("order") or []) if current else []
    return result


def _upgrade_timing(config):
    """旧配置文件：提前量设置仍是旧默认值的，换成新默认值；用户改过的不动。"""
    attack = (config.get("bloodmoon") or {}).get("attack") if isinstance(config, dict) else None
    if isinstance(attack, dict) and "timing_rev" not in attack:
        new = default_config()["bloodmoon"]["attack"]
        for key, old in (("lead_ms", 150), ("auto_tune", False), ("adaptive_shots", False)):
            if attack.get(key, old) == old:
                attack[key] = new[key]
        attack["timing_rev"] = new["timing_rev"]
    return config


def _validate_bloodmoon(raw) -> dict:
    """血月战场参数：保存模式、功能开关与阈值，不接受任何运行态字段。"""
    default = default_config()["bloodmoon"]
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or set(raw) - set(default):
        raise ValueError("bloodmoon配置只接受 " + "/".join(default))
    merged = copy.deepcopy(default)
    for key, value in copy.deepcopy(raw).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    if type(merged["enabled"]) is not bool:
        raise ValueError("bloodmoon.enabled 必须是布尔开关")
    if merged["profile"] not in ("semi", "farm", "auto"):
        raise ValueError("血月运行模式无效")
    limits = merged["power_limits"]
    role = merged["power_role"]
    if not isinstance(role, str) or (role and not role.isdecimal()) or not isinstance(limits, dict):
        raise ValueError("血月角色配置无效")
    if any(not isinstance(k, str) or not k.isdecimal() or type(v) is not int or not 0 < v <= BLOODMOON_POWER_MAX
           for k, v in limits.items()):
        raise ValueError("血月角色战力上限无效")
    farm = merged["farm"]
    if not isinstance(farm, dict) or set(farm) != set(default["farm"]):
        raise ValueError("刨地配置字段无效")
    if any(type(farm[k]) is not bool for k in ("enabled", "march", "escape", "mark")):
        raise ValueError("刨地开关必须是布尔值")
    if type(farm["reserve_ms"]) is not int or not 0 <= farm["reserve_ms"] <= 60000:
        raise ValueError("撤离预留时间须为 0 至 60000 毫秒")
    if type(farm["interval_seconds"]) not in (int, float) or not 0 <= farm["interval_seconds"] <= 3600:
        raise ValueError("刨地加速间隔须为 0 至 3600 秒")
    recording = merged["recording"]
    if not isinstance(recording, dict) or set(recording) != {"enabled"} or type(recording["enabled"]) is not bool:
        raise ValueError("bloodmoon.recording 只接受布尔开关 enabled")
    probe = merged["flag_probe"]
    if not isinstance(probe, dict) or set(probe) - {"refresh_seconds", "top_members"}:
        raise ValueError("bloodmoon.flag_probe 只接受 refresh_seconds/top_members")
    if type(probe["refresh_seconds"]) is not int or not 1 <= probe["refresh_seconds"] <= 3600:
        raise ValueError("战旗探测刷新间隔必须是1至3600秒的整数")
    if type(probe["top_members"]) is not int or not 1 <= probe["top_members"] <= 50:
        raise ValueError("每个阴司默认显示人数必须是1至50的整数")
    speed = merged["speed_up"]
    if not isinstance(speed, dict) or set(speed) - {"enabled", "max_times", "safety_margin_seconds", "poll_seconds", "interval_seconds"}:
        raise ValueError("bloodmoon.speed_up 只接受 enabled/max_times/safety_margin_seconds/poll_seconds/interval_seconds")
    if type(speed["enabled"]) is not bool:
        raise ValueError("bloodmoon.speed_up.enabled 必须是布尔开关")
    for label, low, high in (("max_times", 0, 99), ("safety_margin_seconds", 0, 60), ("poll_seconds", 1, 60)):
        value = speed[label]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"bloodmoon.speed_up.{label} 必须是{low}至{high}的整数")
    speed["max_times"] = 0  # 兼容旧配置，自动行军不再按次数停止
    interval = speed["interval_seconds"]
    if type(interval) not in (int, float) or not 0 <= interval <= 3600 or not math.isfinite(interval):
        raise ValueError("bloodmoon.speed_up.interval_seconds 必须是0至3600的有限数值（秒，支持小数）")
    attack = merged["attack"]
    if isinstance(attack, dict):  # 已去掉的“复活进场连发”，旧配置里还有
        attack.pop("revive_spam", None)
        attack.pop("revive_spam_ms", None)
    if not isinstance(attack, dict) or set(attack) - set(default["attack"]):
        raise ValueError("bloodmoon.attack 只接受 " + "/".join(default["attack"]))
    if attack["mode"] not in ("predictive", "event"):
        raise ValueError("bloodmoon.attack.mode 必须是 predictive 或 event")
    if type(attack["enabled"]) is not bool:
        raise ValueError("bloodmoon.attack.enabled 必须是布尔开关")
    if type(attack["lowest_power_first"]) is not bool:
        raise ValueError("bloodmoon.attack.lowest_power_first 必须是布尔开关")
    if type(attack["interval_ms"]) is not int or not 1 <= attack["interval_ms"] <= 10000:
        raise ValueError("bloodmoon.attack.interval_ms 必须是1至10000的整数毫秒")
    if type(attack["dynamic_lead"]) is not bool:
        raise ValueError("bloodmoon.attack.dynamic_lead 必须是布尔开关")
    if type(attack["lead_ms"]) is not int or not 0 <= attack["lead_ms"] <= 10000:
        raise ValueError("bloodmoon.attack.lead_ms 必须是0至10000的整数毫秒（0关闭提前尝试）")
    if type(attack["win_rate"]) is not int or not 0 <= attack["win_rate"] <= 99:
        raise ValueError("bloodmoon.attack.win_rate 必须是0至99的整数百分数（0 = 只比本体战力）")
    if any(type(attack[k]) is not bool for k in ("auto_tune", "adaptive_shots")):
        raise ValueError("bloodmoon.attack.auto_tune / adaptive_shots 必须是布尔开关")
    if type(attack["timing_rev"]) is not int:
        raise ValueError("bloodmoon.attack.timing_rev 必须是整数")
    if type(attack["calibrate"]) is not bool:
        raise ValueError("bloodmoon.attack.calibrate 必须是布尔开关")
    for key in ("shot_gap_ms", "barrier_arrival_ms", "barrier_battle_ms", "barrier_guard_ms"):
        if type(attack[key]) is not int or not 0 <= attack[key] <= 1000:
            raise ValueError(f"bloodmoon.attack.{key} 必须是0至1000的整数毫秒")
    if type(attack["power_ratio"]) is not int or not 10 <= attack["power_ratio"] <= 200:
        raise ValueError("自动攻击战力比例必须是10至200的整数百分数")
    if type(attack["power_limit"]) is not int or not 0 <= attack["power_limit"] <= BLOODMOON_POWER_MAX:
        raise ValueError("自动攻击战力上限必须是非负整数（0表示不限制）")
    if type(attack["max_battles"]) is not int or not 0 <= attack["max_battles"] <= 999:
        raise ValueError("自动攻击单轮最多场次必须是0至999的整数（0表示不限制）")
    # Retain the legacy key for old files/clients, but retire its stopping rule.
    attack['max_battles'] = 0
    if type(attack["wait_seconds"]) is not int or not 0 <= attack["wait_seconds"] <= 60:
        raise ValueError("自动攻击两场之间的等待必须是0至60秒的整数")
    auto = merged["auto"]
    if not isinstance(auto, dict) or set(auto) != set(default["auto"]):
        raise ValueError("bloodmoon.auto 字段无效")
    if any(type(auto[k]) is not bool for k in ("seek", "avoid", "revive", "speed", "storm")):
        raise ValueError("全自动开关必须是布尔值")
    if type(auto["pill_limit"]) is not int or not 0 <= auto["pill_limit"] <= 999:
        raise ValueError("复活丹上限必须是0至999的整数")
    if type(auto["min_energy"]) is not int or not 0 <= auto["min_energy"] <= 100:
        raise ValueError("最低耐力必须是0至100的整数（0 = 不处理）")
    if type(auto["storm_threats"]) is not int or not 1 <= auto["storm_threats"] <= 10:
        raise ValueError("自动强攻的强敌上限必须是1至10的整数")
    if type(auto["storm_kills"]) is not int or not 2 <= auto["storm_kills"] <= 50:
        raise ValueError("自动强攻的可杀人数必须是2至50的整数")
    if auto["low_energy"] not in ("rebirth", "crash"):
        raise ValueError("低耐力处理方式只能是 rebirth 或 crash")
    relations = merged["relations"]
    if not isinstance(relations, dict) or set(relations) != set(default["relations"]):
        raise ValueError("bloodmoon.relations 字段无效")
    legions = relations["legions"]
    if not isinstance(legions, dict) or any(not isinstance(k, str) or not k.isdecimal() or v not in ("enemy", "neutral", "ally")
                                            for k, v in legions.items()):
        raise ValueError("阴司关系只能是 enemy/neutral/ally，并按阴司 ID 保存")
    order = relations["order"]
    if not isinstance(order, list) or any(not isinstance(k, str) or not k.isdecimal() for k in order) or len(set(order)) != len(order):
        raise ValueError("攻打顺序必须是不重复的阴司 ID 列表")
    day = relations["legions_day"]
    if not isinstance(day, str) or (day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)):
        raise ValueError("阴司关系的有效日期必须是 YYYY-MM-DD 或空")
    if relations["default"] not in ("enemy", "neutral") or relations["priority"] not in ("weighted", "strict"):
        raise ValueError("阴司关系的默认关系或优先方式无效")
    if relations["ally_farm_rule"] not in ("digging", "grudge"):
        raise ValueError("友方刨地者的击杀条件无效")
    if type(relations["neutral_weight"]) is not int or not 0 <= relations["neutral_weight"] <= 100:
        raise ValueError("中立权重必须是0至100的整数百分数")
    if type(relations["ally_farm_line_wan"]) not in (int, float) or not 0 <= relations["ally_farm_line_wan"] <= BLOODMOON_POWER_MAX / 10000:
        raise ValueError("友方刨地战力线必须是非负数（万）")
    if type(relations["ally_threat"]) is not bool or type(relations["ally_cover"]) is not bool:
        raise ValueError("阴司关系开关必须是布尔值")
    mark = merged["stealth_mark"]
    if not isinstance(mark, dict) or set(mark) - {"enabled"} or type(mark["enabled"]) is not bool:
        raise ValueError("bloodmoon.stealth_mark 只接受 enabled 布尔开关")
    forecast = merged["hp_forecast"]
    if not isinstance(forecast, dict) or set(forecast) != {"enabled"} or type(forecast["enabled"]) is not bool:
        raise ValueError("bloodmoon.hp_forecast 只接受 enabled 布尔开关")
    voice = merged['voice_assist']
    if not isinstance(voice, dict) or set(voice) != {'enabled'} or type(voice['enabled']) is not bool:
        raise ValueError('bloodmoon.voice_assist 只接受 enabled 布尔开关')
    return merged


class PluginConfigStore(QObject):
    changed = Signal(dict)

    def __init__(self, path: Path | None = None, parent=None):
        super().__init__(parent)
        self.revision = 0
        self.path = Path(path) if path is not None else default_config_path()
        if self.path.exists():
            with self.path.open(encoding="utf-8-sig") as file:
                self._config = validate_config(_upgrade_timing(json.load(file, object_pairs_hook=_unique)))
        else:
            self._config = validate_config(default_config())

    def snapshot(self, *sections: str) -> dict:
        """Copy only requested branches for UI polling. No arguments returns all."""
        if sections:
            return copy.deepcopy({key: self._config[key] for key in sections})
        return copy.deepcopy(self._config)

    def set_auction(self, kind, *, selected=None, catalog=None, replace_catalog=False, plan=None):
        raw = self.snapshot()
        if selected is not None:
            raw['auction'][kind]['selected'] = selected
        if catalog is not None:
            if replace_catalog:
                raw['auction'][kind]['catalog'] = dict(catalog)
            else:
                raw['auction'][kind]['catalog'].update(catalog)
        if plan is not None:
            if kind != 'theater':
                raise ValueError('只有酆都拍卖有目录计划')
            raw['auction'][kind]['plan'] = plan
        self._commit(raw)

    def _commit(self, raw: dict) -> None:
        validated = validate_config(raw)
        if validated == self._config:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(validated, file, ensure_ascii=False, indent=2, allow_nan=False)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self._config = validated
        self.revision += 1
        self.changed.emit(self.snapshot())

    def set_daily_enabled(self, enabled: bool) -> None:
        raw = self.snapshot()
        raw["daily"]["enabled"] = enabled
        self._commit(raw)

    def set_player_enabled(self, enabled: bool) -> None:
        raw = self.snapshot()
        raw["player"]["enabled"] = enabled
        self._commit(raw)

    def set_game_overlays(self, enabled: bool) -> None:
        raw=self.snapshot()
        raw['ui']['game_overlays']=enabled
        self._commit(raw)

    def set_ui_flag(self, key, enabled):
        if key not in POLLING_DEFAULTS:
            raise ValueError('未知后台开关')
        raw = self.snapshot()
        raw['ui'][key] = enabled
        self._commit(raw)

    def set_legion_scan_auto_start(self, enabled: bool) -> None:
        raw=self.snapshot()
        raw['ui']['legion_scan_auto_start']=enabled
        self._commit(raw)

    def set_gold_reserve(self, value: int) -> None:
        raw = self.snapshot()
        raw['ui']['gold_reserve'] = int(value)
        self._commit(raw)

    def set_ui_delay(self, delay_ms: int) -> None:
        raw = self.snapshot()
        raw["ui"]["delay_ms"] = delay_ms
        self._commit(raw)

    def set_activity_average_drop(self, count: int) -> None:
        raw = self.snapshot()
        raw['ui']['activity_average_drop'] = count
        self._commit(raw)

    def set_activity_include_former_members(self, enabled: bool) -> None:
        raw = self.snapshot()
        raw['ui']['activity_include_former_members'] = enabled
        self._commit(raw)

    def set_keep_awake_on_ac(self, enabled: bool) -> None:
        raw = self.snapshot()
        raw['ui']['keep_awake_on_ac'] = enabled
        self._commit(raw)

    def set_wechat_reconnect(self, enabled: bool, seconds: int) -> None:
        raw = self.snapshot()
        raw['ui'].update(wechat_reconnect=enabled, reconnect_seconds=seconds)
        self._commit(raw)


    def set_treasure(self, patch: dict) -> None:
        raw = self.snapshot()
        raw["treasure"].update(copy.deepcopy(patch))
        self._commit(raw)

    def set_damage(self, patch: dict) -> None:
        raw = self.snapshot()
        raw["damage"].update(copy.deepcopy(patch))
        self._commit(raw)

    def set_desire(self, patch: dict) -> None:
        raw = self.snapshot()
        raw["desire"].update(copy.deepcopy(patch))
        self._commit(raw)

    def set_battle_assist(self, config: dict) -> None:
        raw = self.snapshot()
        raw["battle_assist"] = copy.deepcopy(config)
        self._commit(raw)

    def set_bloodmoon(self, patch: dict) -> None:
        raw = self.snapshot()
        section = raw["bloodmoon"]
        role = section.get("power_role")
        if role and "power_limit" in (patch.get("attack") or {}) and "power_role" not in patch:
            value = patch["attack"]["power_limit"]
            if value:
                section["power_limits"][role] = value
            else:
                section["power_limits"].pop(role, None)
        # 子段是合并而不是整体替换：只改一个阈值时不能把同段的其它字段冲掉。
        for key, value in copy.deepcopy(patch).items():
            if isinstance(value, dict) and isinstance(section.get(key), dict):
                section[key].update(value)
            else:
                section[key] = value
        self._commit(raw)

    def set_voice(self, config: dict) -> None:
        raw = self.snapshot()
        raw['voice'] = copy.deepcopy(config)
        self._commit(raw)

    def set_all_tasks_enabled(self, enabled: bool) -> None:
        """全选／反选：统一设置九个任务开关；daily.enabled 只表示“是否有启用任务”。"""
        raw = self.snapshot()
        for task in raw["daily"]["tasks"].values():
            task["enabled"] = enabled
        raw["daily"]["enabled"] = enabled
        self._commit(raw)

    def set_task_enabled(self, task_id: str, enabled: bool) -> None:
        self.update_task(task_id, {"enabled": enabled})

    def update_task(self, task_id: str, patch: dict) -> None:
        raw = self.snapshot()
        if task_id not in raw["daily"]["tasks"]:
            raise ValueError(f"未知子任务：{task_id}")
        task = raw["daily"]["tasks"][task_id]
        for key, value in patch.items():
            if key in {"params", "schedule"} and isinstance(value, dict):
                task[key].update(copy.deepcopy(value))
            else:
                task[key] = copy.deepcopy(value)
        self._commit(raw)
