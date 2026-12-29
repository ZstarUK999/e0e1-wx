"""PVE辅助的配置与界面：根页面、符咒自动管理、控制链、钟馗伏魔。控制链次数包含第一次手动释放。"""
from __future__ import annotations

import copy
import math

# 与战斗侧支持清单保持一致；时长由战斗侧按实际技能等级计算。
BOOKS = (
    (110100, "铜钱鬼剑", 0), (110200, "断佛手", 0),
    (110300, "玄水瓶", 0), (110400, "风沙琵琶", 2),
    (110500, "火焰山", 0), (110600, "青女", 0),
    (110800, "石敢当", 2), (110900, "业火幡", 2), (111000, "雷公", 2),
    (111200, "风煞阵", 3), (111300, "遣将阵", 0), (111400, "霜轮阵", 0),
    (111500, "万尸瀑", 0), (111600, "傩戏铃", 0), (111700, "黄天令", 0),
)


# 离线显示默认参考：当前配置8阶基础技能；战斗中用本场等级与觉醒替换。
DEFAULT_TIMING = {'110100': (8, 6), '110200': (16, 4), '110300': (20, 4), '110400': (20, 20), '110500': (15, 5), '110600': (18, 6), '110800': (20, 4), '110900': (12, 12), '111000': (20, 3), '111200': (12, 4), '111300': (24, 12), '111400': (20, 6), '111500': (20, 10), '111600': (20, 8), '111700': (40, 10)}


# 符咒四系（ElementalType）与品质（SkillQuality），数值与游戏配置一致。
TALISMAN_ELEMENTS = ((1, "火"), (2, "水"), (3, "土"), (4, "风"))
TALISMAN_QUALITIES = ((1, "白"), (2, "蓝"), (3, "紫"), (4, "橙"))


def battle_assist_active(config):
    """是否需要加载战斗脚本：符咒自动管理有自己的开关，不依赖「启用PVE辅助」。"""
    config = config or {}
    return bool(config.get("enabled") or (config.get("talisman") or {}).get("enabled"))


def default_battle_assist():
    return {"enabled": False, "shijue": False, "shijue_wanshi_sync": False, "auto_speed": False, "gate_auto": False, "stage_auto": False, "ghost_gate_finish": False,
            "shijue_settings": {"count": 0, "interval": 0.0},
            "talisman": {"enabled": False, "keep": {str(key): [4] for key, _ in TALISMAN_ELEMENTS}},
            "zhongkui": {"enabled": False, "show_monsters": True, "monster_count": 5, "unlock_speed": True, "lantern_auto_pet": False, "lantern_pet_lead": 0.5},
            "books": {str(key): {"enabled": False, "count": count, "interval": 0.0}
                      for key, _, count in BOOKS}}


def _validate_talisman(raw, default):
    if not isinstance(raw, dict) or set(raw) - set(default):
        raise ValueError("符咒自动管理只接受 enabled/keep")
    enabled, keep = raw.get("enabled", default["enabled"]), raw.get("keep", default["keep"])
    if type(enabled) is not bool:
        raise ValueError("符咒自动管理开关须为布尔值")
    if not isinstance(keep, dict) or set(keep) - set(default["keep"]):
        raise ValueError("保留符咒包含未知颜色")
    known = {quality for quality, _ in TALISMAN_QUALITIES}
    if any(not isinstance(v, list) or any(type(q) is not int or q not in known for q in v) for v in keep.values()):
        raise ValueError("保留符咒的品质须为1白、2蓝、3紫、4橙")
    return {"enabled": enabled, "keep": {key: sorted(set(keep.get(key, value))) for key, value in default["keep"].items()}}


def validate_battle_assist(raw):
    default = default_battle_assist()
    if raw is None:
        return default
    if not isinstance(raw, dict) or set(raw) - set(default):
        raise ValueError("battle_assist 只接受 enabled/shijue/shijue_wanshi_sync/shijue_settings/auto_speed/gate_auto/stage_auto/ghost_gate_finish/talisman/books/zhongkui")
    result = copy.deepcopy(default)
    for key in ("enabled", "shijue", "shijue_wanshi_sync", "auto_speed", "gate_auto", "stage_auto", "ghost_gate_finish"):
        value = raw.get(key, result[key])
        if type(value) is not bool:
            raise ValueError(f"battle_assist.{key} 必须是布尔开关")
        result[key] = value
    setting = raw.get('shijue_settings', {})
    if not isinstance(setting, dict) or set(setting) - {'count', 'interval'}:
        raise ValueError('十绝阵只接受count/interval')
    count, interval = setting.get('count', 0), setting.get('interval', 0.0)
    if type(count) is not int or not 0 <= count <= 10000:
        raise ValueError('十绝阵次数须为0持续或1至10000的整数')
    if type(interval) not in (int, float) or not math.isfinite(interval) or not 0 <= interval <= 3600:
        raise ValueError('十绝阵释放间隔须为0按冷却或0至3600秒')
    result['shijue_settings'] = {'count': count, 'interval': float(interval)}
    result["talisman"] = _validate_talisman(raw.get("talisman", {}), result["talisman"])
    zhongkui = raw.get("zhongkui", {})
    if not isinstance(zhongkui, dict) or set(zhongkui) - set(result["zhongkui"]):
        raise ValueError("钟馗伏魔包含未知设置")
    for key, value in zhongkui.items():
        if key == "monster_count":
            if type(value) is not int or not 1 <= value <= 20:
                raise ValueError("怪物显示数量须为1至20的整数")
        elif key == "lantern_pet_lead":
            if type(value) not in (int, float) or not math.isfinite(value) or not 0.3 <= value <= 1.5:
                raise ValueError("提灯减疗提前量须为0.30至1.50个战斗秒")
            value = float(value)
        elif type(value) is not bool:
            raise ValueError("钟馗伏魔开关须为布尔值")
        result["zhongkui"][key] = value
    books = raw.get("books", {})
    if not isinstance(books, dict) or set(books) - set(result["books"]):
        raise ValueError("控制链包含未知天书")
    for key, value in books.items():
        if not isinstance(value, dict) or not {"enabled", "count"} <= set(value) or set(value) - {"enabled", "count", "interval"}:
            raise ValueError("每本天书只接受 enabled/count/interval")
        if type(value["enabled"]) is not bool or type(value["count"]) is not int or not 0 <= value["count"] <= 20:
            raise ValueError("天书开关须为布尔值，次数须为0自动或1至20的整数")
        interval = value.get("interval", 0.0)
        if type(interval) not in (int, float) or not math.isfinite(interval) or not 0 <= interval <= 3600:
            raise ValueError("施法间隔须为0自动或0至3600秒的有限数值")
        result["books"][key] = {**value, "interval": float(interval)}
    return result


def create_battle_assist_panel(store, *, root=False):
    """root=True 为「PVE辅助」根页面；否则为「控制链」子页面。两页共用总开关，各存各的设置。"""
    return _create_root_panel(store) if root else _create_chain_panel(store)


def _set_quietly(widget, value):
    from PySide6.QtCore import QSignalBlocker
    from PySide6.QtWidgets import QCheckBox
    blocker = QSignalBlocker(widget)
    widget.setChecked(value) if isinstance(widget, QCheckBox) else widget.setValue(value)
    del blocker


def _save_battle_assist(store, message, sync, change):
    """在最新配置上只改本页的设置，其它页面的设置原样保留。"""
    data = store.snapshot()["battle_assist"]
    change(data)
    try:
        store.set_battle_assist(data)
        message.setText("设置已保存")
    except (OSError, ValueError) as exc:
        message.setText(f"保存失败：{exc}")
        sync(store.snapshot())


def _scrollable(panel):
    from PySide6.QtWidgets import QFrame, QScrollArea
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(panel)
    return scroll


def _create_root_panel(store):
    from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
    from .build_info import current as build_info

    panel = QWidget()
    layout = QVBoxLayout(panel)
    title = QLabel("PVE辅助")
    title.setObjectName("panelTitle")
    layout.addWidget(title)
    enabled = QCheckBox("启用PVE辅助")
    enabled.setObjectName("battle_assist.enabled")
    layout.addWidget(enabled)
    auto_speed = QCheckBox("解锁3倍速按钮（推关、走阴／肉鸽、鬼门关、酆都战场、诡道深渊）")
    auto_speed.setObjectName("battle_assist.auto_speed")
    auto_speed.setToolTip("需要启用PVE辅助；仅解锁倍率按钮，点击最高档可切换3倍速，也可手动切回其他倍率。不会自动切换或锁定倍率。")
    layout.addWidget(auto_speed)
    gate_auto = QCheckBox("手动进场时自动堵门（鬼门关、诡道深渊、钟馗伏魔普通25关）")
    gate_auto.setObjectName("battle_assist.gate_auto")
    gate_auto.setToolTip("手动进场后在出怪口轮放天书、打符腾位。鬼门关自动斩杀，等待正常结算。优先于控制链和提前退出。")
    layout.addWidget(gate_auto)
    gate_note = QLabel("只管你手动进场的对局，日常「堵门玩法」不受这个开关影响。需同时勾选「启用PVE辅助」，由你手动进入鬼门关、诡道深渊或钟馗伏魔普通版（进阶无尽版不接管），插件不进场、不换装、不追残怪。\n"
                       "在出怪口轮放全部合法可付的天书（放得少的先放），火土富余时复放铜钱鬼剑、断佛手；"
                       "满手前只打必要的散牌，保留对子与即将三合一的牌；接管阵眼鬼仆。\n"
                       "鬼门关出现斩杀线时斩杀一次并等待正常结算；原生已自动斩杀则不接管。"
                       "人工拖牌、弹窗时让出控制；关闭开关立即停手。每场摘要写入插件日志（战斗诊断 gate-summary）。")
    gate_note.setWordWrap(True)
    layout.addWidget(gate_note)
    drill = QWidget()
    drill_line = QHBoxLayout(drill)
    drill_line.setContentsMargins(0, 0, 0, 0)
    drill_kind = QComboBox()
    drill_kind.setObjectName("battle_assist.gate_drill.kind")
    drill_kind.addItem("鬼门关", "gate")
    drill_kind.addItem("诡道深渊", "abyss")
    drill_kind.addItem("钟馗伏魔普通版", "zhongkui")
    drill_button = QPushButton("测试自动堵门（本地演练）")
    drill_button.setObjectName("battle_assist.gate_drill")
    drill_button.setToolTip("用实战时保存的本角色阵容在本地战场跑一局，不进正式入口、不消耗次数、不上报成绩。"
                            "没打过对应关卡时借用首领演练阵容、用默认关卡。")
    drill_button.setEnabled(False)
    drill_line.addWidget(drill_kind)
    drill_line.addWidget(drill_button, 1)
    layout.addWidget(drill)
    drill_status = QLabel("")
    drill_status.setObjectName("battle_assist.gate_drill.status")
    drill_status.setWordWrap(True)
    layout.addWidget(drill_status)
    stage_auto = QCheckBox("手动进场时自动推关（主线关卡，未实战验证）")
    stage_auto.setObjectName("battle_assist.stage_auto")
    stage_auto.setToolTip("需同时勾选「启用PVE辅助」，由你手动进入主线关卡。先放遣将阵让近身精英撞真身，"
                          "吃不掉的精英和首领用青女、霜轮阵等接力控制，九九消寒图铺在被控住的怪脚下，剩余符能放伤害书。"
                          "接管期间控制链和十绝循环不运行；关闭开关立即停手。")
    layout.addWidget(stage_auto)
    switches = {"enabled": enabled, "auto_speed": auto_speed, "gate_auto": gate_auto, "stage_auto": stage_auto}
    if not build_info().is_release:
        # 仅开发版：发行版既不显示开关，运行时也不会执行（见 battle_assist_runtime.js）。
        ghost_gate = QCheckBox("鬼门关：最后饕餮出现斩杀线时自动斩杀，并立即暂停退出（开发版）")
        ghost_gate.setObjectName("battle_assist.ghost_gate_finish")
        ghost_gate.setToolTip("需要启用PVE辅助；仅鬼门关。最后一波Boss血量归零出现斩杀线时立即斩杀，"
                              "最后一波计入结算后按暂停→退出战斗的原生流程退出（按当前已有收益结算）。")
        layout.addWidget(ghost_gate)
        switches["ghost_gate_finish"] = ghost_gate
    message = QLabel("")
    message.setWordWrap(True)
    layout.addWidget(message)
    layout.addStretch()

    def sync(state):
        for key, box in switches.items():
            _set_quietly(box, state["battle_assist"][key])

    def save():
        _save_battle_assist(store, message, sync,
                            lambda data: data.update({key: box.isChecked() for key, box in switches.items()}))

    for box in switches.values():
        box.toggled.connect(save)
    store.changed.connect(sync)
    sync(store.snapshot())
    scroll = _scrollable(panel)
    scroll.gate_drill_button = drill_button
    scroll.gate_drill_kind = drill_kind
    scroll.gate_drill_status = drill_status
    return scroll


def create_talisman_panel(store):
    from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QVBoxLayout, QWidget

    panel = QWidget()
    layout = QVBoxLayout(panel)
    title = QLabel("符咒自动管理")
    title.setObjectName("panelTitle")
    layout.addWidget(title)
    enabled = QCheckBox("启用符咒自动管理")
    enabled.setObjectName("battle_assist.talisman.enabled")
    layout.addWidget(enabled)
    note = QLabel("手动对局时自动合成、释放符咒，不需要另外打开「启用PVE辅助」。\n"
                  "勾选的符咒会保留在手里，由你自己打；没勾的先留着凑三合一，满手快抽牌时打出最不值得留的一张，不能再合成的直接打出。")
    note.setWordWrap(True)
    layout.addWidget(note)
    grid = QGridLayout()
    grid.addWidget(QLabel("保留"), 0, 0)
    for column, (_, name) in enumerate(TALISMAN_QUALITIES, 1):
        grid.addWidget(QLabel(name), 0, column)
    keep = {}
    for line, (element, element_name) in enumerate(TALISMAN_ELEMENTS, 1):
        grid.addWidget(QLabel(element_name), line, 0)
        for column, (quality, quality_name) in enumerate(TALISMAN_QUALITIES, 1):
            box = QCheckBox()
            box.setObjectName(f"battle_assist.talisman.keep.{element}.{quality}")
            box.setAccessibleName(f"保留{element_name}系{quality_name}色符咒")
            box.setToolTip(box.accessibleName())
            grid.addWidget(box, line, column)
            keep[str(element), quality] = box
    grid.setColumnStretch(len(TALISMAN_QUALITIES) + 1, 1)
    layout.addLayout(grid)
    limits = QLabel("三张相同的符咒游戏会自动合成，勾了保留也一样。手里全是保留的符咒时不会腾位，满手会错过抽牌。\n"
                    "首领、自动堵门和 PVP 对局不受影响。对局中，游戏自带的自动用牌不再打符咒，鬼仆和法器照旧。")
    limits.setWordWrap(True)
    layout.addWidget(limits)
    message = QLabel("")
    message.setWordWrap(True)
    layout.addWidget(message)
    layout.addStretch()

    def sync(state):
        data = state["battle_assist"]["talisman"]
        _set_quietly(enabled, data["enabled"])
        for (element, quality), box in keep.items():
            _set_quietly(box, quality in data["keep"][element])

    def save():
        _save_battle_assist(store, message, sync, lambda data: data.update(talisman={
            "enabled": enabled.isChecked(),
            "keep": {str(element): [quality for quality, _ in TALISMAN_QUALITIES if keep[str(element), quality].isChecked()]
                     for element, _ in TALISMAN_ELEMENTS}}))

    for box in (enabled, *keep.values()):
        box.toggled.connect(save)
    store.changed.connect(sync)
    sync(store.snapshot())
    return _scrollable(panel)


def _create_chain_panel(store):
    from PySide6.QtCore import QSignalBlocker
    from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

    panel = QWidget()
    layout = QVBoxLayout(panel)
    title = QLabel("控制链")
    title.setObjectName("panelTitle")
    layout.addWidget(title)
    enabled = QCheckBox("启用PVE辅助")
    enabled.setObjectName("battle_assist.enabled")
    layout.addWidget(enabled)
    note = QLabel("首次手动释放启动该本辅助；再次手动释放停止。次数包含第一次手动释放。\n"
                  "按战斗时间衔接，冷却未好则顺延完整周期；战斗结束清空本场记录。\n"
                  "按本场实际技能（含觉醒）读取冷却与主效果时长；无持续效果时按冷却衔接。\n"
                  "次数选自动时，按本场冷却÷主效果时长向上取整；指定数字则按你的设置。\n"
                  "间隔设为0时自动取 min(主效果时长, 攻击周期÷数量)；也可指定秒数。\n"
                  "青女、霜轮采用基础冰冻时长，实际控制受敌方抗性影响。数量可按阵容调整。")
    note.setWordWrap(True)
    layout.addWidget(note)
    form = QFormLayout()
    layout.addLayout(form)
    fields = {}
    timing_rows = {}
    for key, name, _ in BOOKS:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        toggle, count = QCheckBox("开启"), QSpinBox()
        toggle.setObjectName(f"battle_assist.{key}.enabled")
        count.setObjectName(f"battle_assist.{key}.count")
        count.setRange(0, 20)
        count.setSpecialValueText("自动（按本场等级）")
        count.setSuffix(" 次（含首放）")
        interval = QDoubleSpinBox()
        interval.setObjectName(f"battle_assist.{key}.interval")
        interval.setRange(0, 3600)
        interval.setDecimals(2)
        interval.setSingleStep(0.1)
        interval.setSpecialValueText("释放间隔0秒")
        interval.setPrefix("释放间隔")
        interval.setSuffix("秒")
        interval.setMinimumWidth(120)
        interval.setToolTip("相对上一本的施法时间偏移；0为自动。冷却未好时顺延攻击周期。")
        line.addWidget(toggle)
        line.addWidget(count)
        line.addWidget(interval)
        reset = QPushButton("复位")
        reset.setObjectName(f"battle_assist.{key}.reset_interval")
        reset.setToolTip("将本书的施法偏移 l 恢复为自动计算，保留开关和次数")
        reset.clicked.connect(lambda checked=False, field=interval: field.setValue(0))
        line.addWidget(reset)
        line.addStretch()
        form.addRow(name, row)
        fields[str(key)] = (toggle, count, interval)
    shijue = QCheckBox("显示十绝阵悬浮开关（每场默认关闭）")
    shijue.setObjectName("battle_assist.shijue")
    layout.addWidget(shijue)
    wanshi_sync = QCheckBox("十绝阵万尸水卡秒（每次都比万尸水晚0.1秒放）")
    wanshi_sync.setObjectName("battle_assist.shijue_wanshi_sync")
    wanshi_sync.setToolTip("适合只放一个万尸水（万尸瀑）：以本场第一个万尸水为准，它每轮出手后0.1战斗秒放十绝。\n"
                           "还没放万尸水时十绝先等；没带万尸水时按原设置释放。释放间隔改作两次十绝的最短间隔。\n"
                           "只影响悬浮开关打开后的自动释放，手动拖放不受影响。")
    layout.addWidget(wanshi_sync)
    shijue_count = QSpinBox()
    shijue_count.setObjectName('battle_assist.shijue.count')
    shijue_count.setRange(0, 10000)
    shijue_count.setSpecialValueText('持续释放')
    shijue_count.setSuffix(' 次')
    shijue_interval = QDoubleSpinBox()
    shijue_interval.setObjectName('battle_assist.shijue.interval')
    shijue_interval.setRange(0, 3600)
    shijue_interval.setDecimals(2)
    shijue_interval.setSpecialValueText('按冷却释放')
    shijue_interval.setSuffix(' 秒')
    shijue_form = QFormLayout()
    shijue_form.addRow('十绝阵释放次数', shijue_count)
    shijue_form.addRow('十绝阵释放间隔', shijue_interval)
    layout.addLayout(shijue_form)
    hint = QLabel("控制链布好后，在游戏内打开「十绝阵」。以本场首次成功释放为起点，间隔20秒时，首次在13秒释放则在33、53、73…秒检查；冷却或能量不足跳过本轮，等下个整周期。每次打开重新计数；0次表示持续，0秒表示按冷却释放。")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    message = QLabel("")
    message.setWordWrap(True)
    layout.addWidget(message)
    layout.addStretch()

    def refresh_previews():
        for key, (_, count, interval) in fields.items():
            timing = timing_rows.get(key)
            if timing is None:
                period, duration = DEFAULT_TIMING[key]
                interval.setToolTip("默认参考：8阶基础技能；进入对战后按本场等级与觉醒更新。0为自动，复位恢复自动。")
            else:
                period, duration = timing['period'], timing['duration']
                interval.setToolTip("按本场等级与觉醒计算。此值为公式中的 l；冷却未好时顺延完整攻击周期。")
            target = count.value() or max(1, min(20, math.ceil(period / duration)))
            automatic = min(duration, period / target)
            text = f"释放间隔{automatic:g}秒" if automatic == int(automatic) else f"释放间隔{automatic}秒"
            blocker = QSignalBlocker(interval)
            interval.setSpecialValueText(text)
            interval.setMinimumWidth(max(160, interval.fontMetrics().horizontalAdvance(text) + 52))
            del blocker

    def set_timing_preview(rows):
        timing_rows.clear()
        for value in rows:
            if not isinstance(value, dict):continue
            if not all(type(value.get(k)) in (int,float) and math.isfinite(value[k]) and value[k]>0
                       for k in ('period','duration','level')):continue
            timing_rows[str(value.get('id'))] = {**value, 'recommendedCount': max(1,min(20,math.ceil(value['period']/value['duration'])))}
        refresh_previews()

    def sync(state):
        data = state["battle_assist"]
        pairs = [(enabled, data["enabled"]), (shijue, data["shijue"]), (wanshi_sync, data["shijue_wanshi_sync"]),
                 (shijue_count, data['shijue_settings']['count']), (shijue_interval, data['shijue_settings']['interval'])]
        for key, (toggle, count, interval) in fields.items():
            pairs.extend([(toggle, data["books"][key]["enabled"]), (count, data["books"][key]["count"]), (interval, data["books"][key]["interval"])])
        for widget, value in pairs:
            _set_quietly(widget, value)
        refresh_previews()

    def save():
        _save_battle_assist(store, message, sync, lambda data: data.update({
            "enabled": enabled.isChecked(), "shijue": shijue.isChecked(), "shijue_wanshi_sync": wanshi_sync.isChecked(),
            "shijue_settings": {'count': shijue_count.value(), 'interval': shijue_interval.value()},
            "books": {key: {"enabled": toggle.isChecked(), "count": count.value(), "interval": interval.value()}
                      for key, (toggle, count, interval) in fields.items()}}))

    for box in (enabled, shijue, wanshi_sync):
        box.toggled.connect(save)
    shijue_count.valueChanged.connect(save)
    shijue_interval.valueChanged.connect(save)
    for toggle, count, interval in fields.values():
        toggle.toggled.connect(save)
        count.valueChanged.connect(save)
        interval.valueChanged.connect(save)
    store.changed.connect(sync)
    sync(store.snapshot())
    scroll = _scrollable(panel)
    scroll.set_timing_preview = set_timing_preview
    return scroll


def create_zhongkui_panel(store):
    from PySide6.QtCore import QSignalBlocker
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QCheckBox, QSpinBox, QDoubleSpinBox, QFormLayout, QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView
    from PySide6.QtCore import Qt
    from .build_info import current as build_info
    allow_lantern_pet=not build_info().is_release
    panel=QWidget();layout=QVBoxLayout(panel)
    title=QLabel("钟馗伏魔");title.setObjectName("panelTitle");layout.addWidget(title)
    master=QCheckBox("启用PVE辅助");master.setObjectName("battle_assist.enabled");layout.addWidget(master)
    widgets={}
    switches=[("enabled","启用钟馗伏魔"),("show_monsters","显示最低存活波次的怪物与位置箭头"),
              ("unlock_speed","提前显示并启用3倍加速图标（无需释放15本天书）")]
    if allow_lantern_pet:switches.append(("lantern_auto_pet","自动释放更鬼 · 进场默认开启"))
    for key,text in switches:
        box=QCheckBox(text);box.setObjectName("zhongkui."+key);layout.addWidget(box);widgets[key]=box
    count=QSpinBox();count.setRange(1,20);count.setSuffix(" 个");count.setObjectName("zhongkui.monster_count")
    form=QFormLayout();form.addRow("怪物显示数量",count);layout.addLayout(form);widgets["monster_count"]=count
    numeric_widgets=[count]
    note_text="仅PvE；怪物列表和加速仅在钟馗伏魔中生效。默认显示5个，死亡后保留2秒。\n游戏内点击圆球展开，点击收起可恢复圆球；展开后选择控制链或钟馗伏魔。\n3倍按钮提前可用，是否切换到3倍由玩家点击决定。"
    if allow_lantern_pet:
        lead=QDoubleSpinBox();lead.setRange(0.3,1.5);lead.setDecimals(2);lead.setSingleStep(0.05)
        lead.setSuffix(" 战斗秒");lead.setObjectName("zhongkui.lantern_pet_lead")
        lead.setToolTip("默认提前0.50个战斗秒；3倍速时约合0.17秒现实时间。")
        form.addRow("提灯减疗提前量",lead);widgets["lantern_pet_lead"]=lead;numeric_widgets.append(lead)
        note_text+="\n提灯减疗：出战更鬼须有「万象天地」。最低波次未受控提灯发射前按提前量自动释放；悬浮窗可切换本场开关。"
    note=QLabel(note_text)
    note.setWordWrap(True);layout.addWidget(note)
    status=QLabel('等待钟馗伏魔战斗');status.setObjectName('zhongkui.live_status');layout.addWidget(status)
    table=QTableWidget(0,5);table.setObjectName('zhongkui.monsters')
    table.setHorizontalHeaderLabels(['怪物','波次','当前血量 / 总血量','血量比例','状态'])
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
    layout.addWidget(table)
    def set_monster_status(value, stale=False):
        if stale:
            status.setText('连接中断，以下保留最后一次数据（非实时）')
            return
        table.setRowCount(0)
        if not isinstance(value,dict) or not value.get('active'):
            status.setText('等待钟馗伏魔战斗')
            return
        rows=[m for m in value.get('monsters',[]) if isinstance(m,dict)][:20]
        live=[m.get('wave') for m in rows if not m.get('deadUntil') and isinstance(m.get('wave'),(int,float))]
        status.setText(f'最低存活波次：第{min(live):g}波 · 实时同步' if live else
                       '波次配置未匹配' if value.get('waveUnavailable') else '等待怪物入场')
        table.setRowCount(len(rows))
        def number(v):
            return f'{v:,.0f}' if type(v) in (int,float) and math.isfinite(v) else '—'
        for row,m in enumerate(rows):
            ratio=m.get('ratio',0)
            percent=f'{ratio*100:.2f}%' if type(ratio) in (int,float) and math.isfinite(ratio) else '—'
            values=[str(m.get('name','未知怪物')),str(m.get('wave','—')),
                    number(m.get('hp'))+' / '+number(m.get('max')),percent,'已死亡' if m.get('deadUntil') else '存活']
            for col,text in enumerate(values):table.setItem(row,col,QTableWidgetItem(text))
    panel.set_monster_status=set_monster_status
    def sync(state):
        data=state["battle_assist"]
        for widget,value in [(master,data["enabled"]),*[(w,data["zhongkui"][k]) for k,w in widgets.items()]]:
            blocker=QSignalBlocker(widget)
            widget.setValue(value) if widget in numeric_widgets else widget.setChecked(value)
            del blocker
    def save():
        data=store.snapshot()["battle_assist"];data["enabled"]=master.isChecked()
        data["zhongkui"].update({k:(w.value() if w in numeric_widgets else w.isChecked()) for k,w in widgets.items()})
        store.set_battle_assist(data)
    master.toggled.connect(save)
    for key,w in widgets.items():
        (w.valueChanged if w in numeric_widgets else w.toggled).connect(save)
    store.changed.connect(sync);sync(store.snapshot());return panel
