"""插件GUI配置表单。开关即时保存，其他参数点击保存后生效。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from datetime import datetime
from decimal import Decimal

LOG = logging.getLogger('plugin_manager.configuration')

from PySide6.QtCore import QSignalBlocker, QSize, QTime, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTimeEdit, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QListWidget, QListWidgetItem,
)

from .feature_flags import AUCTION_TASKS, task_enabled
from .desire_report.aggregate import KIND_NAMES
from .store import (BLOODMOON_POWER_MAX, PRIORITY_MAX, RATIO_MIN, SECONDS_MAX, PluginConfigStore,
                    active_relations, beijing_today)


def set_checked(box: QCheckBox, enabled: bool) -> None:
    if box.isChecked() == enabled:
        return
    blocker = QSignalBlocker(box)
    box.setChecked(enabled)
    del blocker


class DailyPanel(QWidget):
    automation_requested = Signal(bool)

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        heading = QLabel("日常自动化")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        layout.addWidget(QLabel("开关立即保存；具体参数在左侧子节点配置。"))
        self.master = QCheckBox("全选／反选全部任务")
        self.master.setObjectName("daily.enabled")
        self.toggles = {}
        layout.addWidget(self.master)
        self.run_button = QPushButton("开始日常自动化")
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self._toggle_automation)
        layout.addWidget(self.run_button)
        self.automation_state = QLabel("自动化未启动，勾选的任务不会自动执行")
        self.automation_state.setWordWrap(True)
        layout.addWidget(self.automation_state)
        self.automation_running = False
        labels = {"energy": "体力扫荡", "offline_reward": "每小时挂机收益", "free_summon": "8小时免费召唤", "pet_hatch": "阴契自动解封", "pet_fodder": "狗粮自动合成", "sanshi_tombs": "三尸墓藏收取／重开", "artifact_tombs": "法器墓藏收取／重开", "sanshi_raid": "三尸盗掠", "artifact_raid": "法器盗掠", "sanshi_fill": "三尸填土", "artifact_fill": "法器填土", "arena": "定时斗法", "routine_market": "黄泉集市", "routine_fixed": "固定玩法", "routine_legion": "阴司日常", "boss_daily": "首领对战", "pve_daily": "堵门玩法"}
        for task_id, task in store.snapshot()['daily']['tasks'].items():
            if task_id in AUCTION_TASKS:
                labels[task_id] = task['name']
        for task_id, label in labels.items():
            if not task_enabled(task_id):
                continue
            box = QCheckBox(label)
            box.setObjectName(task_id + ".enabled")
            layout.addWidget(box)
            self.toggles[task_id] = box
            box.toggled.connect(lambda enabled, key=task_id: self._change(key, enabled))
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch()
        self.master.toggled.connect(lambda enabled: self._change(None, enabled))
        store.changed.connect(self.sync)
        self.sync(store.snapshot())

    def _change(self, key, enabled):
        try:
            if key is None:
                self.store.set_all_tasks_enabled(enabled)
            else:
                self.store.set_task_enabled(key, enabled)
            self.message.setText("开关已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def _toggle_automation(self):
        self.automation_requested.emit(not self.automation_running)

    def set_automation_running(self, running):
        self.automation_running = bool(running)
        self.run_button.setText("停止日常自动化" if running else "开始日常自动化")
        enabled = sum(1 for task in self.store.snapshot()["daily"]["tasks"].values() if task["enabled"])
        self.automation_state.setText(f"自动化运行中：{enabled} 个任务已启用" if running
                                      else "自动化未启动，勾选的任务不会自动执行")

    def set_automation_ready(self, ready):
        self.run_button.setEnabled(bool(ready) or self.automation_running)

    def sync(self, state):
        set_checked(self.master, all(task["enabled"] for task in state["daily"]["tasks"].values()))
        for key, box in self.toggles.items():
            set_checked(box, state["daily"]["tasks"][key]["enabled"])


def _checkable_tree(tree: QTreeWidget) -> QTreeWidget:
    """勾选表的显式勾选框：Windows 原生勾选图形在浅色主题上是近白色，勾上后看不出来。"""
    from package.ui.styles import TOKENS
    tree.setStyleSheet(f'''
        QTreeWidget::indicator {{ width: 14px; height: 14px; border-radius: 4px;
            border: 1px solid {TOKENS['border_strong']}; background: {TOKENS['bg_panel']}; }}
        QTreeWidget::indicator:checked {{ image: none;
            background: {TOKENS['accent']}; border-color: {TOKENS['accent']}; }}
        QTreeWidget::indicator:unchecked {{ image: none; }}
    ''')
    return tree


class TaskPanel(QGroupBox):
    """一个实际任务的开关和参数，不保存当前会话运行状态。"""

    # 黄泉集市：只读拉取今日在售，不产生任何购买。
    stock_requested = Signal(str)
    # 斗法：只读拉取玩家名单，供勾选"不挑战"。
    exclude_requested = Signal(str, str)
    # 首领对战：只读读取本人当前出战配置。
    loadout_requested = Signal(str)

    def _fill_players(self, tree, selected, rows):
        """斗法勾选表：拉到的名单 + 已保存但不在名单里的 ID（保留勾选，下一轮仍有效）。

        本软件固定不挑战的玩家在执行时自动排除，界面上不出现。"""
        from package.daily_tasks.routine import HIDDEN_PLAYER_IDS
        chosen = [int(v) for v in selected or [] if int(v) not in HIDDEN_PLAYER_IDS]
        listed = {}
        for row in rows or []:
            pid = int(row.get("id") or 0)
            if pid > 0 and pid not in HIDDEN_PLAYER_IDS:
                listed[pid] = row
        for pid in chosen:
            listed.setdefault(pid, {"id": pid})
        tree.blockSignals(True)
        tree.clear()
        items = {}
        for pid, row in listed.items():
            item = QTreeWidgetItem(["", str(row.get("name") or ""), str(pid), str(row.get("legion") or "")])
            item.setData(2, Qt.ItemDataRole.UserRole, pid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if pid in chosen else Qt.CheckState.Unchecked)
            tree.addTopLevelItem(item)
            items[pid] = item
        tree.blockSignals(False)
        return items

    def _fill_excluded(self, selected, rows):
        self.exclude_rows = self._fill_players(self.exclude_tree, selected, rows)

    def set_exclude_rows(self, rows):
        """拉取到的名单：合并进来，已勾选的保持勾选。"""
        if hasattr(self, "exclude_tree"):
            self._fill_excluded(self.checked_excluded_ids(), rows)

    def _fill_cross(self, selected, rows):
        self.cross_rows = self._fill_players(self.cross_tree, selected, rows)

    def set_cross_rows(self, rows):
        if hasattr(self, "cross_tree"):
            self._fill_cross(self.checked_cross_ids(), rows)

    def checked_cross_ids(self):
        if not hasattr(self, "cross_rows"):
            return []
        return [pid for pid, item in self.cross_rows.items() if item.checkState(0) == Qt.CheckState.Checked]

    def checked_excluded_ids(self):
        if not hasattr(self, "exclude_rows"):
            return []
        return [player_id for player_id, item in self.exclude_rows.items()
                if item.checkState(0) == Qt.CheckState.Checked]

    def __init__(self, store: PluginConfigStore, task_id: str):
        task = store.snapshot("daily")["daily"]["tasks"][task_id]
        super().__init__(task["name"])
        self.store, self.task_id = store, task_id
        self.fields = {}
        layout = QVBoxLayout(self)
        self.enabled = QCheckBox("启用此任务")
        self.enabled.setObjectName(task_id + ".enabled")
        layout.addWidget(self.enabled)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(self.form)
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("高级调度参数")
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_toggle.setStyleSheet('QToolButton { color: #888; border: none; background: transparent; padding: 2px; text-align: left; }')
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.toggled.connect(lambda opened: self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow))
        self.advanced = QWidget()
        basic_form = self.form
        self.form = QFormLayout(self.advanced)
        self._number("schedule.interval_seconds", "检查间隔（秒）", task["schedule"]["interval_seconds"])
        self._number("timeout_seconds", "单次任务超时（秒）", task["timeout_seconds"])
        self._number("retry_seconds", "失败后检查间隔（秒）", task["retry_seconds"])
        self._integer("priority", "优先级（数值小优先）", task["priority"], minimum=0)
        self.form = basic_form
        self.advanced.hide()
        self.advanced_toggle.toggled.connect(self.advanced.setVisible)
        params = task["params"]
        if task_id in AUCTION_TASKS:
            note = QLabel('在对应拍卖面板勾选商品。日常自动化在游戏开拍前一分钟进入页签，购买由「开始」按钮触发。')
            note.setWordWrap(True)
            self.form.addRow(note)
        if task_id == "energy":
            ratio = QDoubleSpinBox()
            ratio.setRange(RATIO_MIN * 100, 100)
            ratio.setDecimals(1)
            ratio.setSuffix(" %")
            ratio.setValue(params.get("trigger_ratio", 0.9) * 100)
            self._field("params.trigger_ratio", "体力触发阈值", ratio)
            eye = QLineEdit(params.get("formation_eye_name", "双子僵尸"))
            self._field("params.formation_eye_name", "阵眼鬼仆名称", eye)
            recover = QSpinBox()
            recover.setRange(1, 3600)
            recover.setSuffix(" 秒/点")
            recover.setValue(int(params.get("energy_recover_seconds", 420)))
            self._field("params.energy_recover_seconds", "体力恢复间隔", recover)
            note = QLabel("仅比较已有三尸／法器方案；尽量使用现有体力；结束还原原方案和阵眼，不交换培养。")
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == "boss_daily":
            for key, name in (("ship", "黄泉货舫"), ("spider", "每周山蜘蛛"), ("dragon", "跨服真龙（酆都战场，周日 00:00–22:00）")):
                self._bool("params." + key, name, params[key])
            self._build_loadout(layout, params)
            note = QLabel("三个首领每天都把免费次数打满（游戏记最好成绩），已手动打过的次数照算。"
                          "仅用免费次数。"
                          "进场前核对上面的鬼仆、三尸和法器配置，不符就跳过并提示；没穿紫金翎会自动换上，每局打完换回原来的傀儡装。进战斗后会关掉本场的游戏自动用牌，不改你保存的自动设置。"
                          "启用黄泉货舫后，阴司日常不再进场即退出。\n"
                          "测试只用本地阵容快照演练首个勾选的首领，不消耗次数、不上报、不影响日常记录；"
                          "同时核对一次当前出战配置，结果写在测试回执里。")
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == "pve_daily":
            for key, name in (("legion", "鬼门关（开战当天最高难度打一次，20:00 后领奖）"), ("abyss", "诡道深渊（按 1→2→3 星顺序用完挑战券）"),
                              ("zhongkui", "钟馗伏魔普通版（每期词条拉满打一次，领积分奖励）")):
                self._bool("params." + key, name, params[key])
            paid = QSpinBox()
            paid.setRange(0, 3)
            paid.setValue(int(params.get("abyss_paid_sweeps", 0)))
            self._field("params.abyss_paid_sweeps", "诡道深渊金币扫荡次数（每天，0～3）", paid)
            reserve = QSpinBox()
            reserve.setRange(0, 999999999)
            reserve.setSingleStep(1000)
            reserve.setValue(int(params.get("gold_reserve", 8000)))
            self._field("params.gold_reserve", "黄金保留线（低于不花黄金）", reserve)
            note = QLabel("进场后自动堵门出牌，不需要另外打开「PVE辅助」里的开关。"
                          "诡道深渊挑战打完后扫荡：先用完每天 3 次免费扫荡，再按上面的次数做金币扫荡"
                          "（第 1/2/3 次分别 200/400/600 黄金），扣完低于保留线就不扫。"
                          "鬼门关当天已打过（包括手动）不再打；诡道深渊输了当天就停，能打的关都通关后剩券留着；"
                          "钟馗本期已有成绩就不再打。\n测试只读取三个玩法的当前状态，说明这一轮会做什么，不进场、不领奖。")
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == "offline_reward":
            self._number("params.claim_interval_seconds", "领取间隔（秒）", params.get("claim_interval_seconds", 3600))
        elif task_id == 'free_summon':
            note = QLabel('冷却到期后点击正常免费召唤入口；按游戏的8小时冷却安排下次检查。若出现广告，等待正常广告流程完成。')
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == 'pet_hatch':
            from package.daily_tasks.pet_hatch import PET_EGGS, normalize_egg_ids
            from package.ui.styles import TOKENS
            selected_eggs = normalize_egg_ids(params.get('item_ids', []))
            choices = QListWidget()
            choices.setMinimumHeight(240)
            # Explicit indicators remain visible when the native checked glyph is
            # drawn against our light application stylesheet.
            choices.setStyleSheet(f'''
                QListWidget::indicator {{ width: 14px; height: 14px; border-radius: 4px;
                    border: 1px solid {TOKENS['border_strong']}; background: {TOKENS['bg_panel']}; }}
                QListWidget::indicator:checked {{ image: none;
                    background: {TOKENS['accent']}; border-color: {TOKENS['accent']}; }}
                QListWidget::indicator:unchecked {{ image: none; }}
            ''')
            for id, name in reversed(PET_EGGS):
                item = QListWidgetItem(name, choices)
                item.setData(Qt.ItemDataRole.UserRole, id)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if id in selected_eggs else Qt.CheckState.Unchecked)
            self._field('params.item_ids', '自动解封种类（可多选）', choices)
            note = QLabel('按实际品质从高到低解封；同品质按道具排序。先一键领取已完成阴契、点击空白关闭结果，再填满可用解封槽和已解锁的等待队列。不购买槽位或使用黄金加速。阴契不足时每30分钟后台复查；正在解封的按完成时间领取，等待期间不打开页面。')
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == 'pet_fodder':
            note = QLabel('从畜生道开始，依次处理饿鬼道和人道；进阶到地狱道后不再使用。\n'
                          '按进度0+0、1+1、3+3一次养一只；进度7只献祭一次：先用进度0合出刚好补满所需的材料\n'
                          '（每次合成都可能提前进阶），再把进度7献祭给它，补满燃魂灯那次必定突破，不溢出。\n'
                          '自动关闭进阶弹窗。不使用锁定、出战或编队中的鬼仆，不使用献祭道具。')
            note.setWordWrap(True)
            layout.addWidget(note)
            from package.daily_tasks.pet_fodder import PAD_STREAK_MAX, PadCounter, pad_path, pad_streak
            streak = QSpinBox()
            streak.setRange(0, PAD_STREAK_MAX)
            streak.setValue(pad_streak(params))
            self._field('params.pad_streak', '垫子：连续未提前进阶几次后暂停（0=不暂停）', streak)
            self.pad = PadCounter(pad_path(store.path))
            pad_note = QLabel('献祭未进阶记1次，提前进阶清零；补满燃魂灯那次的必定突破不计。'
                              '暂停后可手动献祭高阶鬼仆，再点下面的按钮继续；调高次数也会继续。')
            pad_note.setWordWrap(True)
            layout.addWidget(pad_note)
            self.pad_status = QLabel()
            layout.addWidget(self.pad_status)
            self.pad_reset = QPushButton('清零垫子并继续合成')
            self.pad_reset.setObjectName('pet_fodder.pad_reset')
            self.pad_reset.clicked.connect(self._reset_pad)
            layout.addWidget(self.pad_reset)
            self._show_pad()
            # The task writes the counter after every sacrifice; poll the small
            # file so the panel follows along while merging runs.
            self.pad_timer = QTimer(self)
            self.pad_timer.timeout.connect(self._show_pad)
            self.pad_timer.start(2000)
        elif task_id.endswith("_tombs"):
            self._bool("params.recruit", "重开后发布正常招募", params.get("recruit", True))
        elif task_id.endswith("_raid"):
            self._integer("params.minimum_tombs", "单个目标最少可盗墓数", params.get("minimum_tombs", 16))
            self._number("params.rescan_seconds", "未找到目标时重扫（秒）", params.get("rescan_seconds", 60))
        elif task_id.endswith("_fill"):
            note = QLabel("有剩余次数且目标可以填土就执行，不设置墓葬数量门槛。")
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id in ("routine_market", "routine_fixed", "routine_legion"):
            reserve = QSpinBox()
            reserve.setRange(0, 999999999)
            reserve.setSingleStep(1000)
            reserve.setValue(int(params.get("gold_reserve", store.snapshot("ui")["ui"].get("gold_reserve", 8000))))
            self._field("params.gold_reserve", "黄金保留线（低于不花黄金）", reserve)
            if task_id == "routine_market":
                self._bool("params.market_refresh", "用刷新次数刷出勾选商品", params.get("market_refresh", True))
                self.station = _checkable_tree(QTreeWidget())
                self.station.setHeaderLabels(["驿站商品", "类型", "价格", "今日状态"])
                self.station.setMinimumHeight(240)
                self.station.setRootIsDecorated(False)
                for column, width in ((0, 200), (1, 70), (2, 110), (3, 110)):
                    self.station.setColumnWidth(column, width)
                self.station.itemChanged.connect(self._station_changed)
                self.station.setObjectName("routine_market.station")
                self.station_rows = {}
                self._fill_station(params.get("market_items", []), None)
                layout.addWidget(QLabel("无常驿站商品池（勾选的会购买；类型「兑换」的花黄金，受保留线限制）"))
                layout.addWidget(self.station)
                self.station_pull = QPushButton("读取今日在售")
                self.station_pull.setObjectName("routine_market.pull")
                self.station_pull.clicked.connect(lambda: self.stock_requested.emit(self.task_id))
                layout.addWidget(self.station_pull)
                note = QLabel("页面打开时按游戏配置列出整个驿站商品池，点「读取今日在售」可标出今天实际在售与已购数量。"
                              "每天到点自动购买勾选项，再用刷新次数继续找。每天领取每周限购、法器和鬼仆商店的赠礼，视频赠礼仅有免广告权益时领取。")
                note.setWordWrap(True)
                layout.addWidget(note)
            elif task_id == "routine_fixed":
                # 旧配置只有一个合并的 tomb_paid_times，作为两边的初始值。
                legacy = int(params.get("tomb_paid_times", 0))
                for key, title in (("tomb_paid_sanshi", "三尸墓葬黄金收获次数"), ("tomb_paid_artifact", "法器墓葬黄金收获次数")):
                    paid = QSpinBox()
                    paid.setRange(0, 99)
                    paid.setValue(int(params.get(key, legacy)))
                    self._field("params." + key, title, paid)
                note = QLabel("五行狱：有可快速挑战的新难度就快速挑战两次（会吃掉当天次数），没有就扫荡；攻击不达标跳过。\n"
                              "黑雾之境：换上贪财最高方案扫荡3次；有新关卡可解锁时跳过扫荡。\n"
                              "阴墟墓葬：三尸、法器各自先用完免费快速收获，再按上面各自的黄金次数收获（受保留线限制），不换套装。")
                note.setWordWrap(True)
                layout.addWidget(note)
            else:
                note = QLabel("每天记录一次成员贡献（在阴司透视「每日贡献」里看）、签到、阴司通宝、砍一刀、鬼门关。每小时领取已达标的俸禄，直到全部档位领完。若首领对战已托管货舫则跳过，否则首次运送后立即退出。20:00 后人数超过 50 才买砍价商品，23:00 售价为负也买；"
                              "鬼门关只在备战阶段处理，10:00 起选强化等级最高的分路入驻，再用铜钱次数强化到要花黄金为止。")
                note.setWordWrap(True)
                layout.addWidget(note)
        elif task_id == "arena":
            # 两个板块各用自己的表单：本区斗法按时间窗执行；巅峰斗法（跨服）由「阴司日常」节点执行。
            main_form = self.form
            local = QGroupBox("本区斗法")
            local_layout = QVBoxLayout(local)
            self.form = QFormLayout()
            local_layout.addLayout(self.form)
            for key, title in (("start", "开始时间（北京时间）"), ("end", "截止时间（北京时间）")):
                editor = QTimeEdit(QTime.fromString(task["schedule"][key], "HH:mm"))
                editor.setDisplayFormat("HH:mm")
                self._field("schedule." + key, title, editor)
            self._bool("params.continuous", "时间窗内连续挑战", params.get("continuous", True))
            self._bool("params.skip_battle", "点击官方跳过战斗", params.get("skip_battle", True))
            self.exclude_tree = _checkable_tree(QTreeWidget())
            self.exclude_tree.setHeaderLabels(["不挑战", "玩家", "ID", "阴司"])
            self.exclude_tree.setRootIsDecorated(False)
            self.exclude_tree.setMinimumHeight(220)
            for column, width in ((0, 60), (1, 150), (2, 110), (3, 150)):
                self.exclude_tree.setColumnWidth(column, width)
            self.exclude_tree.setObjectName("arena.exclude")
            self.exclude_rows = {}
            self._fill_excluded(params.get("excluded_player_ids", []), None)
            local_layout.addWidget(QLabel("勾选的玩家不会被挑战："))
            local_layout.addWidget(self.exclude_tree)
            self.exclude_pull = QPushButton("打开斗法排行并读取当前名单")
            self.exclude_pull.setObjectName("arena.exclude.pull")
            self.exclude_pull.clicked.connect(lambda: self.exclude_requested.emit(self.task_id, "arena"))
            local_layout.addWidget(self.exclude_pull)
            layout.addWidget(local)
            # 巅峰斗法板块：分组名单单独一份勾选，和本区斗法互不影响。
            cross = QGroupBox("巅峰斗法（跨服）")
            cross_layout = QVBoxLayout(cross)
            note = QLabel("由「阴司日常」节点执行（需开启阴司日常），不受上面本区斗法的开始/截止时间影响。"
                          "自动报名并预报名下一轮；正赛期间每天在截止前几分钟开打，截止时间取"
                          "「当天 24:00」与「结算开始」中较早的那个（最后一天是 22:00）。"
                          "按积分从高到低挑，不看战力，每名对手每天一次。")
            note.setWordWrap(True)
            cross_layout.addWidget(note)
            self.form = QFormLayout()
            cross_layout.addLayout(self.form)
            lead = QSpinBox()
            lead.setRange(1, 120)
            lead.setSuffix(" 分钟")
            lead.setValue(int(params.get("cross_arena_lead_minutes", 5)))
            self._field("params.cross_arena_lead_minutes", "每天截止前多少分钟开打", lead)
            buy = QSpinBox()
            buy.setRange(0, 99)
            buy.setValue(int(params.get("cross_arena_buy_tickets", 0)))
            self._field("params.cross_arena_buy_tickets", "每天最多购买挑战券", buy)
            self._bool("params.skip_same_legion", "不挑战本阴司玩家", params.get("skip_same_legion", False))
            self.cross_tree = _checkable_tree(QTreeWidget())
            self.cross_tree.setHeaderLabels(["不挑战", "玩家", "ID", "阴司"])
            self.cross_tree.setRootIsDecorated(False)
            self.cross_tree.setMinimumHeight(200)
            for column, width in ((0, 60), (1, 150), (2, 110), (3, 150)):
                self.cross_tree.setColumnWidth(column, width)
            self.cross_tree.setObjectName("routine_legion.cross")
            self.cross_rows = {}
            self._fill_cross(params.get("cross_arena_excluded_ids", []), None)
            cross_layout.addWidget(QLabel("勾选的玩家不会被挑战："))
            cross_layout.addWidget(self.cross_tree)
            self.cross_pull = QPushButton("打开巅峰斗法并读取当前名单")
            self.cross_pull.setObjectName("routine_legion.cross.pull")
            self.cross_pull.clicked.connect(lambda: self.exclude_requested.emit(self.task_id, "cross"))
            cross_layout.addWidget(self.cross_pull)
            layout.addWidget(cross)
            self.form = main_form
        layout.addWidget(self.advanced_toggle)
        layout.addWidget(self.advanced)
        self.save_button = QPushButton("保存参数")
        self.save_button.setObjectName(task_id + ".save")
        layout.addWidget(self.save_button)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.runtime_message = QLabel("运行服务尚未接入")
        self.runtime_message.setWordWrap(True)
        layout.addWidget(self.runtime_message)
        from package.daily_tasks.challenge_training import LOCAL_CHALLENGES
        self.test_button = QPushButton("测试首领对战（本地演练）" if task_id == "boss_daily" else
                                      "测试流程（本地样例）" if task_id in LOCAL_CHALLENGES else "测试执行")
        self.test_button.setObjectName(task_id + ".test")
        self.test_button.setEnabled(False)
        layout.addWidget(self.test_button)
        self.enabled.toggled.connect(self._toggle)
        self.save_button.clicked.connect(self.save)
        store.changed.connect(self.sync_switch)
        set_checked(self.enabled, task["enabled"])

    # ── 首领对战：出战配置（按角色保存，正式挑战前核对） ──
    LOADOUT_ROWS = (("eye", "阵眼鬼仆"), ("link0", "连携1"), ("link1", "连携2"), ("link2", "连携3"),
                    ("sanshi", "三尸方案"), ("artifact", "法器"), ("temper", "法器淬炼方案"),
                    ("artifact_desire", "法器三尸方案"))
    LOADOUT_PLANS = (("sanshi", "sanshi"), ("artifact", "artifacts"), ("temper", "tempers"),
                     ("artifact_desire", "artifact_desires"))

    def _build_loadout(self, layout, params):
        import copy
        box = QGroupBox("出战配置（正式挑战前核对，不符则当天不进场）")
        box_layout = QVBoxLayout(box)
        self.loadouts = copy.deepcopy(params.get("loadouts") or {})
        self.loadout_role = None
        self.loadout_status = QLabel(self._saved_loadouts_text())
        self.loadout_status.setWordWrap(True)
        box_layout.addWidget(self.loadout_status)
        form = QFormLayout()
        self.loadout_boxes = {}
        for key, title in self.LOADOUT_ROWS:
            combo = QComboBox()
            combo.setObjectName("boss_daily.loadout." + key)
            combo.addItem("不检查", None)
            combo.setEnabled(False)
            form.addRow(title, combo)
            self.loadout_boxes[key] = combo
        self.loadout_zijin = QCheckBox("进场前自动穿上傀儡装「紫金翎」，打完换回")
        self.loadout_zijin.setObjectName("boss_daily.loadout.zijin")
        self.loadout_zijin.setChecked(True)
        self.loadout_zijin.setEnabled(False)
        form.addRow(self.loadout_zijin)
        box_layout.addLayout(form)
        self.loadout_pull = QPushButton("读取当前出战配置")
        self.loadout_pull.setObjectName("boss_daily.loadout.pull")
        self.loadout_pull.clicked.connect(lambda: self.loadout_requested.emit(self.task_id))
        box_layout.addWidget(self.loadout_pull)
        layout.addWidget(box)

    def _saved_loadouts_text(self):
        roles = sorted(self.loadouts)
        if not roles:
            return "尚未保存出战配置：正式挑战只要求紫金翎，没穿会自动换上。点「读取当前出战配置」后可设置。"
        return "已保存出战配置的角色：" + "、".join(roles) + "。读取后可查看或修改当前角色的配置。"

    @staticmethod
    def _pet_label(pet):
        if not pet:
            return "空"
        return f"{pet['name']}（轮回{pet['stage']}）" if pet.get("stage") else str(pet["name"])

    def set_loadout_state(self, state):
        """用游戏里读到的本人数据填选项；该角色有保存值就显示保存值，没有就填入当前配置。"""
        role = str(state.get("role") or "")
        current, options = state.get("current"), state.get("options")
        if not role.isdigit() or not isinstance(current, dict) or not isinstance(options, dict):
            raise ValueError("出战配置回执无效")
        saved = self.loadouts.get(role)
        pets = [(p["cfg"], self._pet_label(p)) for p in options.get("pets") or []]

        def fill(key, items, chosen):
            combo = self.loadout_boxes[key]
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("不检查", None)
                for value, text in items:
                    combo.addItem(text, value)
                if chosen is not None and combo.findData(chosen) < 0:
                    combo.addItem(f"{chosen}（当前不可用）", chosen)
                combo.setCurrentIndex(0 if chosen is None else combo.findData(chosen))
            combo.setEnabled(True)

        pick = (lambda key, now: saved.get(key)) if saved is not None else (lambda key, now: now)
        fill("eye", pets, pick("eye", (current.get("eye") or {}).get("cfg")))
        links_now = [p.get("cfg") for p in current.get("links") or []]
        links_saved = (saved or {}).get("links") or []
        for i in range(3):
            source = links_saved if saved is not None else links_now
            fill(f"link{i}", pets, source[i] if i < len(source) else None)
        for key, option in self.LOADOUT_PLANS:
            fill(key, [(o["id"], o["name"]) for o in options.get(option) or []], pick(key, current.get(key)))
        self.loadout_zijin.setChecked(bool(saved.get("zijin", True)) if saved is not None else True)
        self.loadout_zijin.setEnabled(True)
        self.loadout_role = role
        names = {key: {o["id"]: o["name"] for o in options.get(option) or []} for key, option in self.LOADOUT_PLANS}
        plan = lambda key: names[key].get(current.get(key), "未读取") if current.get(key) is not None else "未读取"
        worn = "、".join(f["name"] for f in current.get("fashion") or []) or "未读取"
        now = (f"角色 {role} 当前：阵眼 {self._pet_label(current.get('eye'))}；连携 "
               + ("、".join(self._pet_label(p) for p in current.get("links") or []) or "无")
               + f"；三尸 {plan('sanshi')}；法器 {plan('artifact')}·{plan('temper')}；法器三尸 {plan('artifact_desire')}"
               + f"；傀儡装 {worn}")
        if saved is None:
            tail = "\n该角色尚未保存配置，下面已填入当前配置，确认后点「保存参数」生效。"
        else:
            problems = state.get("problems") or []
            tail = "\n与已保存配置一致。" if not problems else "\n与已保存配置不符：" + "；".join(problems)
        self.loadout_status.setText(now + tail)

    def loadout_value(self):
        data = lambda key: self.loadout_boxes[key].currentData()
        return {"eye": data("eye"), "links": [data(f"link{i}") for i in range(3)],
                **{key: data(key) for key, _ in self.LOADOUT_PLANS}, "zijin": self.loadout_zijin.isChecked()}

    # ── 黄泉集市：无常驿站商品勾选表 ──
    def _fill_station(self, selected, stock=None):
        """stock 为 {商品ID: {bought,on_sale}}，缺失时只显示商品池本身。"""
        from package.daily_tasks.station_pool import STATION_POOL
        chosen = set(int(v) for v in selected or [])
        stock = stock or {}
        self.station.blockSignals(True)
        self.station.clear()
        self.station_rows = {}
        for item_id, name, kind, cost_item, cost_num, limit in STATION_POOL:
            price = "免费（看广告）" if kind == 1 else f"黄金 {cost_num}"
            today = stock.get(item_id)
            status = "未读取" if today is None else ("在售" if today.get("on_sale") else "不在售")
            if today is not None and today.get("bought"):
                status += f" · 已买{today['bought']}/{limit}"
            row = QTreeWidgetItem([name, "看广告" if kind == 1 else "兑换", price, status])
            row.setData(0, Qt.ItemDataRole.UserRole, item_id)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(0, Qt.CheckState.Checked if item_id in chosen else Qt.CheckState.Unchecked)
            self.station.addTopLevelItem(row)
            self.station_rows[item_id] = row
        self.station.blockSignals(False)

    def set_station_stock(self, stock):
        """用游戏里的今日在售数据更新第四列，不动勾选。"""
        if not hasattr(self, "station_rows"):
            return
        for item_id, row in self.station_rows.items():
            today = (stock or {}).get(item_id)
            if today is None:
                continue
            status = "在售" if today.get("on_sale") else "不在售"
            if today.get("bought"):
                status += f" · 已买{today['bought']}"
            row.setText(3, status)

    def checked_station_items(self):
        if not hasattr(self, "station_rows"):
            return []
        return [item_id for item_id, row in self.station_rows.items()
                if row.checkState(0) == Qt.CheckState.Checked]

    def _station_changed(self, item, column):
        # 勾选变化只记一条提示；保存仍走"保存参数"。
        if column == 0 and hasattr(self, "message"):
            self.message.setText(f"驿站勾选已改动，共 {len(self.checked_station_items())} 项，记得保存")

    # ── 狗粮合成：垫子计数 ──
    def _show_pad(self):
        from package.daily_tasks.pet_fodder import pad_streak
        streak = pad_streak(self.store.snapshot()['daily']['tasks']['pet_fodder']['params'])
        misses = self.pad.misses
        limit = f'{misses}/{streak}' if streak else f'{misses}（不暂停）'
        state = '，已暂停，可手动献祭' if streak and misses >= streak else ''
        self.pad_status.setText(f'当前垫子：{limit}{state}')

    def _reset_pad(self):
        try:
            self.pad.reset()
            self.message.setText('垫子已清零，下一轮继续合成')
        except OSError as exc:
            LOG.exception('垫子计数清零失败')
            self.message.setText(f'垫子清零失败：{exc}')
        self._show_pad()

    def _field(self, key, label, widget):
        widget.setObjectName(self.task_id + "." + key)
        self.fields[key] = widget
        self.form.addRow(label, widget)

    def _number(self, key, label, value):
        widget = QDoubleSpinBox()
        widget.setDecimals(3)
        widget.setRange(0.001, SECONDS_MAX)
        widget.setValue(value)
        self._field(key, label, widget)

    def _integer(self, key, label, value, minimum=1):
        widget = QSpinBox()
        widget.setRange(minimum, PRIORITY_MAX)
        widget.setValue(value)
        self._field(key, label, widget)

    def _bool(self, key, label, value):
        widget = QCheckBox()
        widget.setChecked(value)
        self._field(key, label, widget)

    def sync_switch(self, state):
        # 参数输入可能尚未保存，外部开关更新不能覆写它们。
        set_checked(self.enabled, state["daily"]["tasks"][self.task_id]["enabled"])

    def _toggle(self, enabled):
        try:
            self.store.set_task_enabled(self.task_id, enabled)
            self.message.setText("开关已立即保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync_switch(self.store.snapshot())

    def save(self):
        patch = {}
        for key, widget in self.fields.items():
            if isinstance(widget, QListWidget):
                value = [widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.count())
                         if widget.item(i).checkState() == Qt.CheckState.Checked]
            elif isinstance(widget, QTimeEdit):
                value = widget.time().toString("HH:mm")
            elif isinstance(widget, QPlainTextEdit):
                value = [line.strip() for line in widget.toPlainText().splitlines() if line.strip()]
            elif isinstance(widget, QLineEdit):
                value = widget.text().strip()
            elif isinstance(widget, QCheckBox):
                value = widget.isChecked()
            else:
                value = widget.value()
            if key == "params.trigger_ratio":
                value /= 100
            if self.task_id == "routine_market" and "market_items" not in self.fields:
                patch.setdefault("params", {})["market_items"] = self.checked_station_items()
            if self.task_id == "arena" and "params.excluded_player_ids" not in self.fields:
                patch.setdefault("params", {})["excluded_player_ids"] = self.checked_excluded_ids()
            if self.task_id == "arena" and "params.cross_arena_excluded_ids" not in self.fields:
                patch.setdefault("params", {})["cross_arena_excluded_ids"] = self.checked_cross_ids()
            if "." in key:
                section, name = key.split(".", 1)
                patch.setdefault(section, {})[name] = value
            else:
                patch[key] = value
        if self.task_id == "boss_daily" and self.loadout_role:
            self.loadouts[self.loadout_role] = self.loadout_value()
            patch.setdefault("params", {})["loadouts"] = {k: dict(v) for k, v in self.loadouts.items()}
        try:
            self.store.update_task(self.task_id, patch)
            self.message.setText("参数已保存，下一个安全步骤生效")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")


class GlobalPanel(QWidget):
    """全局设置：只影响观察节奏，不改变任何安全检查。"""

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        heading = QLabel("全局设置")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(self.form)
        self.delay = QSpinBox()
        self.delay.setRange(0, 5000)
        self.delay.setSingleStep(100)
        self.delay.setSuffix(" 毫秒")
        self.delay.setValue(store.snapshot("ui")["ui"]["delay_ms"])
        self.form.addRow("UI 操作间隔", self.delay)
        self.game_overlays = QCheckBox("显示日常／PVE游戏悬浮窗")
        self.game_overlays.setObjectName("ui.game_overlays")
        self.game_overlays.setChecked(store.snapshot("ui")["ui"]["game_overlays"])
        self.game_overlays.setToolTip("关闭后移除日常和PVE的自定义悬浮窗，用于白屏对照排查；日常、控制链和3倍按钮功能仍保留。")
        self.form.addRow("游戏悬浮窗", self.game_overlays)
        self.game_overlays.toggled.connect(store.set_game_overlays)
        self.legion_scan_auto_start = QCheckBox('启动时自动进行区段扫描')
        self.legion_scan_auto_start.setObjectName('ui.legion_scan_auto_start')
        self.legion_scan_auto_start.setChecked(store.snapshot('ui')['ui']['legion_scan_auto_start'])
        self.legion_scan_auto_start.setToolTip('默认关闭。开启后，启动辅助及重启游戏连接就绪时自动更新阴司、成员并续扫；关闭后仍可手动启动任务。开关立即保存。')
        # 区段扫描已永久停用（降低服务器负载）：开关不再显示，也不再写配置。
        self.legion_scan_auto_start.setEnabled(False)
        self.legion_scan_auto_start.hide()
        self.wechat_reconnect = QCheckBox('顶号后自动重新打开游戏（仅微信）')
        self.wechat_reconnect.setObjectName('ui.wechat_reconnect')
        self.reconnect_seconds = QSpinBox()
        self.reconnect_seconds.setObjectName('ui.reconnect_seconds')
        self.reconnect_seconds.setRange(1, 86400)
        self.reconnect_seconds.setSuffix(' 秒')
        self.form.addRow('微信顶号重连', self.wechat_reconnect)
        self.form.addRow('顶号后等待时间', self.reconnect_seconds)
        self.wechat_reconnect.setChecked(store.snapshot('ui')['ui']['wechat_reconnect'])
        self.reconnect_seconds.setValue(store.snapshot('ui')['ui']['reconnect_seconds'])
        self.wechat_reconnect.toggled.connect(lambda enabled: store.set_wechat_reconnect(enabled, self.reconnect_seconds.value()))
        self.keep_awake = QCheckBox('日常托管时防熄屏（仅接电源时）')
        self.keep_awake.setObjectName('ui.keep_awake_on_ac')
        self.keep_awake.setToolTip('Mac 锁屏后微信会关闭小程序。开启后，日常托管运行且接着电源时阻止自动熄屏和睡眠；'
                                   '用电池时不阻止。停止托管或退出插件后恢复。手动锁屏和合盖拦不住。开关立即保存。')
        self.keep_awake.setChecked(store.snapshot('ui')['ui']['keep_awake_on_ac'])
        self.keep_awake.toggled.connect(store.set_keep_awake_on_ac)
        if sys.platform == 'darwin':
            self.form.addRow('防熄屏', self.keep_awake)
        else:
            self.keep_awake.setParent(self)
            self.keep_awake.hide()
        note = QLabel("每一步 UI 操作之间等待的时间，方便观察执行过程；只影响节奏，不改变任何安全检查。\n"
                      "微信未打开游戏时自动从最近使用入口启动；顶号后按倒计时重开。游戏客户区纯白／纯黑持续15秒自动重开，连接正常时仅检测前台游戏窗口。"
                      "启动与重开优先复用已验证的入口位置，失效时重新定位并保存。请保持微信已登录，相关入口可见即可。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.save_button = QPushButton("保存全局设置")
        self.save_button.clicked.connect(self.save)
        layout.addWidget(self.save_button)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch()
        store.changed.connect(lambda state: self.sync(state))

    def sync(self, state):
        set_checked(self.game_overlays,state["ui"]["game_overlays"])
        set_checked(self.legion_scan_auto_start,state['ui']['legion_scan_auto_start'])
        set_checked(self.wechat_reconnect, state['ui']['wechat_reconnect'])
        set_checked(self.keep_awake, state['ui']['keep_awake_on_ac'])
        value = state["ui"]["delay_ms"]
        if self.delay.value() != value:
            self.delay.setValue(value)

    def save(self):
        try:
            self.store.set_ui_delay(self.delay.value())
            self.store.set_wechat_reconnect(self.wechat_reconnect.isChecked(), self.reconnect_seconds.value())
            self.message.setText("全局设置已保存，下一次操作生效")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())


class TreasurePanel(QWidget):
    """摸金地图：工具栏脚本的地图导出与画面标注。"""

    dump_requested = Signal()
    overlay_requested = Signal(bool)
    status_requested = Signal()

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        heading = QLabel("摸金地图")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        note = QLabel("读取当前摸金地图缓存（含未探索格子的真实类型）并可在画面上标注；开关立即保存。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.enabled = QCheckBox("启用摸金地图透视")
        self.enabled.setObjectName("treasure.enabled")
        layout.addWidget(self.enabled)
        self.auto_dump = QCheckBox("自动导出地图（按刷新间隔）")
        self.auto_dump.setObjectName("treasure.auto_dump")
        layout.addWidget(self.auto_dump)
        self.overlay = QCheckBox("在画面上显示格子标注")
        self.overlay.setObjectName("treasure.overlay")
        layout.addWidget(self.overlay)
        form = QFormLayout()
        self.refresh = QSpinBox()
        self.refresh.setRange(1, 3600)
        self.refresh.setSuffix(" 秒")
        form.addRow("刷新间隔", self.refresh)
        layout.addLayout(form)
        self.save_button = QPushButton("保存摸金设置")
        layout.addWidget(self.save_button)
        buttons = QHBoxLayout()
        self.dump_button = QPushButton("立即导出地图")
        self.on_button = QPushButton("开启标注")
        self.off_button = QPushButton("关闭标注")
        self.status_button = QPushButton("查询状态")
        for button in (self.dump_button, self.on_button, self.off_button, self.status_button):
            button.setEnabled(False)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.subject = QLabel("等待摸金地图")
        layout.addWidget(self.subject)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.enabled.toggled.connect(lambda value: self._flag("enabled", value))
        self.auto_dump.toggled.connect(lambda value: self._flag("auto_dump", value))
        self.overlay.toggled.connect(lambda value: self._flag("overlay", value))
        self.save_button.clicked.connect(self.save)
        self.dump_button.clicked.connect(self.dump_requested.emit)
        self.on_button.clicked.connect(lambda: self.overlay_requested.emit(True))
        self.off_button.clicked.connect(lambda: self.overlay_requested.emit(False))
        self.status_button.clicked.connect(self.status_requested.emit)
        store.changed.connect(self.sync)
        self.sync(store.snapshot())
        self.set_enabled(False)

    def _flag(self, key, value):
        try:
            self.store.set_treasure({key: value})
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def save(self):
        try:
            self.store.set_treasure({"refresh_seconds": self.refresh.value()})
            self.message.setText("摸金设置已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def sync(self, state):
        treasure = state["treasure"]
        set_checked(self.enabled, treasure["enabled"])
        set_checked(self.auto_dump, treasure["auto_dump"])
        set_checked(self.overlay, treasure["overlay"])
        if self.refresh.value() != treasure["refresh_seconds"]:
            self.refresh.setValue(treasure["refresh_seconds"])

    def set_enabled(self, ready: bool):
        for button in (self.dump_button, self.on_button, self.off_button, self.status_button):
            button.setEnabled(bool(ready))

    def set_map(self, text: str, subject: str):
        self.subject.setText(subject)
        self.text.setPlainText(text)

    def set_message(self, message: str):
        self.message.setText(message)


class PlayerPanel(QWidget):
    def __init__(self, store):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("玩家信息透视"))
        # 绑定ID是白名单用的账号ID（游戏 g.ROLE.id），玩家照这个报给管理员
        self.bound_id = QLabel("绑定ID：未读取")
        layout.addWidget(self.bound_id)
        self.enabled = QCheckBox("启用玩家信息展示")
        layout.addWidget(self.enabled)
        note = QLabel("停留在本页时自动读取游戏里的玩家资料，展示本人完整信息或对方公开信息，仅保留当前会话最近一份。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.subject = QLabel("等待玩家信息")
        layout.addWidget(self.subject)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        self.copy_button, self.export_button = QPushButton("复制"), QPushButton("导出文本")
        self.current_player_button=QPushButton('显示当前游戏页面')
        buttons.addWidget(self.current_player_button)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.export_button)
        layout.addLayout(buttons)
        self.message = QLabel("")
        layout.addWidget(self.message)
        self.enabled.toggled.connect(self._toggle)
        store.changed.connect(lambda state: set_checked(self.enabled, state["player"]["enabled"]))
        set_checked(self.enabled, store.snapshot()["player"]["enabled"])
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def _toggle(self, enabled):
        try:
            self.store.set_player_enabled(enabled)
            self.message.setText("开关已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            set_checked(self.enabled, self.store.snapshot()["player"]["enabled"])


class LegionTree(QTreeWidget):
    """阴司关系表：拖动一行改变攻打顺序。只上报新顺序，由面板保存后重排（直接移动行会丢掉行里的下拉框）。"""
    reordered = Signal(list)

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QTreeWidget.DragDropMode.DragDrop)
        self.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        self.setStyleSheet("QTreeWidget::item { padding: 3px 6px; }")   # 与 updateGeometries 里的行高余量一致，留白再大会裁掉下拉框的字

    def updateGeometries(self):
        """表格自己不滚动：行高放得下关系下拉框，总高度放得下全部阴司。"""
        super().updateGeometries()   # 先摆好表头，后面才知道它占多高
        rows = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        for item in rows:
            combo = self.itemWidget(item, 3)
            if combo is not None:
                combo.ensurePolished()
                size = QSize(0, combo.sizeHint().height() + 6)
                if item.sizeHint(3) != size:
                    item.setSizeHint(3, size)
        # 没有数据时留一行空位。
        body = sum(self.rowHeight(self.indexFromItem(item)) for item in rows) or self.fontMetrics().height() * 2
        margins = self.viewportMargins()   # 表头
        height = margins.top() + margins.bottom() + 2 * self.frameWidth() + body + 2
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)
        super().updateGeometries()   # 行高可能刚变过，按最终尺寸重算滚动范围

    def _id(self, row: int) -> str:
        return self.topLevelItem(row).data(0, Qt.ItemDataRole.UserRole)

    def move(self, lid: str, row: int) -> None:
        """把 lid 插到当前第 row 行之前；友方行不参与排序。"""
        rows = [i for i in range(self.topLevelItemCount()) if self.topLevelItem(i).flags() & Qt.ItemFlag.ItemIsDragEnabled]
        before = [self._id(i) for i in rows]
        if lid not in before:
            return
        ahead = [self._id(i) for i in rows if i < row and self._id(i) != lid]
        after = ahead + [lid] + [key for key in before if key != lid and key not in ahead]
        if after != before:
            self.reordered.emit(after)

    def startDrag(self, _actions):
        # 只用复制：拖动结果是“移动”时，Qt 会自己删掉被拖的那一行。
        super().startDrag(Qt.DropAction.CopyAction)

    def dragEnterEvent(self, event):
        if event.source() is self:
            super().dragEnterEvent(event)
        else:
            event.ignore()

    def dropEvent(self, event):
        item = self.currentItem()
        at = event.position().toPoint()
        target, row = self.itemAt(at), self.topLevelItemCount()
        if target is not None:
            row = self.indexOfTopLevelItem(target) + (at.y() > self.visualItemRect(target).center().y())
        event.accept()
        self.setState(QTreeWidget.State.NoState)
        if item is not None and event.source() is self:
            lid = item.data(0, Qt.ItemDataRole.UserRole)
            QTimer.singleShot(0, lambda: self.move(lid, row))


class BloodmoonPanel(QWidget):
    """血月战场：战旗探测是只读展示，加速与攻击只走正常按钮并保留游戏全部限制。

    战旗探测由「开始/停止探测」按钮控制，运行状态不写配置；其余功能统一跟随总开关，
    但只有游戏在血月地图里、插件就绪时才真正执行。
    """

    probe_requested = Signal(bool)
    mark_requested = Signal(bool)
    diagnose_requested = Signal()
    target_clear_requested = Signal()
    reset_requested = Signal()
    rebuild_requested = Signal(object)

    SUB_SWITCHES = (('speed_up', '自动行军'), ('attack', '启用自动挑战'),
                    ('stealth_mark', '启用隐匿标注与状态检查'),
                    ('hp_forecast', '开启换鬼仆测试（悬浮窗按钮与对局记录）'),
                    ('voice_assist', '启用语音辅助（水旗潜行且战力高于我方最高驻守者；声音与测试在“语音配置”）'))

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        self._recording_status = None
        # 这一页分组多，直接铺会被压扁：整页放进滚动区，各分组按内容取高度。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        outer.addWidget(scroll)
        heading = QLabel("血月战场")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        # 顶部状态条：总开关、就绪、正在运行的子功能、录制状态，一眼看全。
        self.master_status = QLabel()
        self.master_status.setObjectName("bloodmoonStatusBar")
        self.master_status.setWordWrap(True)
        self.master_status.setStyleSheet("QLabel#bloodmoonStatusBar{padding:6px 10px;border-radius:6px;"
                                         "background:rgba(127,127,127,0.12);}")
        layout.addWidget(self.master_status)
        self.enabled = QCheckBox("血月总开关")
        self.enabled.setObjectName("bloodmoon.enabled")
        layout.addWidget(self.enabled)
        self.master_note = QLabel("手动选择目的地。关闭总开关会保留配置，录制独立运行。")
        self.master_note.setWordWrap(True)
        layout.addWidget(self.master_note)
        self.sub_switches = {}
        for key, title in self.SUB_SWITCHES:
            box = QCheckBox(title)
            box.setObjectName('bloodmoon.' + key + '.enabled')
            box.toggled.connect(lambda on, key=key: self._toggle_action(key, on))
            self.sub_switches[key] = box

        self.record_box = self._build_record_box()

        self.probe_box = QGroupBox("战旗与战力（被动读取，按阴司分组）")
        probe_layout = QVBoxLayout(self.probe_box)
        buttons = QHBoxLayout()
        self.probe_start = QPushButton("开始探测")
        self.probe_stop = QPushButton("停止探测")
        self.probe_stop.setEnabled(False)
        buttons.addWidget(self.probe_start)
        buttons.addWidget(self.probe_stop)
        probe_layout.addLayout(buttons)
        probe_form = QFormLayout()
        self.probe_refresh = QSpinBox()
        self.probe_refresh.setRange(1, 3600)
        self.probe_refresh.setSuffix(" 秒")
        self.probe_refresh.setObjectName("bloodmoon.flag_probe.refresh_seconds")
        probe_form.addRow("刷新间隔", self.probe_refresh)
        self.probe_top = QSpinBox()
        self.probe_top.setRange(1, 50)
        self.probe_top.setSuffix(" 人")
        self.probe_top.setObjectName("bloodmoon.flag_probe.top_members")
        probe_form.addRow("每个阴司默认显示", self.probe_top)
        probe_layout.addLayout(probe_form)
        self.probe_subject = QLabel("未开始探测")
        self.probe_subject.setWordWrap(True)
        probe_layout.addWidget(self.probe_subject)
        self.probe_tree = QTreeWidget()
        self.probe_tree.setHeaderLabels(["阴司／成员", "战力", "战旗", "备注"])
        self.probe_tree.setRootIsDecorated(True)
        self.probe_tree.setAlternatingRowColors(True)
        self.probe_tree.setMinimumHeight(240)
        probe_layout.addWidget(self.probe_tree, 1)
        self.probe_box.setToolTip("仅使用战场同步数据和已打开的玩家资料，未下发的战力留空。")

        self.speed_box = QGroupBox("行军加速")
        speed_layout = QVBoxLayout(self.speed_box)
        speed_layout.addWidget(self.sub_switches['speed_up'])
        speed_form = QFormLayout()
        self.speed_interval = QDoubleSpinBox()
        self.speed_interval.setDecimals(3)
        self.speed_interval.setSingleStep(0.1)
        self.speed_interval.setRange(0, 3600)
        self.speed_interval.setSuffix(" 秒")
        self.speed_interval.setObjectName("bloodmoon.speed_up.interval_seconds")
        self.speed_interval.setSpecialValueText("跟随游戏间隔")
        speed_form.addRow("加速间隔", self.speed_interval)
        speed_hint = QLabel("自动加速会持续消耗道具，受游戏冷却和余额限制。")
        speed_hint.setWordWrap(True)
        speed_layout.addWidget(speed_hint)
        speed_layout.addLayout(speed_form)
        self.speed_status = QLabel("未启用")
        self.speed_status.setWordWrap(True)
        speed_layout.addWidget(self.speed_status)
        layout.addWidget(self.speed_box)

        self.attack_box = QGroupBox("自动攻击（当前节点）")
        attack_layout = QVBoxLayout(self.attack_box)
        attack_layout.addWidget(self.sub_switches['attack'])
        attack_form = QFormLayout()
        self.attack_limit = QDoubleSpinBox()
        self.attack_limit.setDecimals(4)
        self.attack_limit.setRange(0, BLOODMOON_POWER_MAX / 10000)
        self.attack_limit.setSuffix(' 万')
        self.attack_limit.setSingleStep(100)
        self.attack_limit.setSpecialValueText("等待读取自身战力")
        self.attack_limit.setObjectName("bloodmoon.attack.power_limit")
        attack_form.addRow("目标战力上限（万）", self.attack_limit)
        strike_row = QHBoxLayout()
        self.strike_label = QLabel(self.TARGET_HINT)
        self.strike_label.setWordWrap(True)
        self.strike_clear = QPushButton("取消目标")
        self.strike_clear.setObjectName("bloodmoon.strike.clear")
        self.strike_clear.setEnabled(False)
        strike_row.addWidget(self.strike_label, 1)
        strike_row.addWidget(self.strike_clear)
        attack_form.addRow(strike_row)
        self.attack_win_rate = QSpinBox()
        self.attack_win_rate.setRange(0, 99)
        self.attack_win_rate.setSuffix(" %")
        self.attack_win_rate.setSpecialValueText("只比本体战力")
        self.attack_win_rate.setObjectName("bloodmoon.attack.win_rate")
        self.attack_win_rate.setToolTip("按胜率模型（本体战力、赛季伤害、耐力）估算我主动挑战的胜率，只挑胜率不低于此值的人。"
                                        "95% 约等于等效战力高出对方 25%。0 = 旧规则：只挑本体战力低于自己的。")
        attack_form.addRow("目标胜率", self.attack_win_rate)
        self.attack_lowest_first = QCheckBox("从最低战力开始攻击")
        self.attack_lowest_first.setObjectName("bloodmoon.attack.lowest_power_first")
        self.attack_lowest_first.setToolTip("开启：优先攻击符合条件中战力最低的玩家；关闭：优先攻击战力最高的玩家。切换后立即保存，下次选敌生效。")
        attack_form.addRow("攻击顺序", self.attack_lowest_first)
        self.attack_mode = QComboBox()
        self.attack_mode.setObjectName("bloodmoon.attack.mode")
        self.attack_mode.addItem("UI触发", "event")
        self.attack_mode.addItem("提前量循环", "predictive")
        execution = QGroupBox("模式与全局设置")
        form = QFormLayout(execution)
        form.addRow("执行方式", self.attack_mode)
        self.execution_hint = QLabel()
        self.execution_hint.setWordWrap(True)
        form.addRow(self.execution_hint)
        self.timing = QWidget()
        timing = QFormLayout(self.timing)
        timing.setContentsMargins(0, 0, 0, 0)
        self.timing_toggle = QCheckBox("展开提前量设置（一般不用改）")
        self.timing_toggle.setObjectName("bloodmoon.timing.expand")
        self.timing_toggle.toggled.connect(lambda _on: self._sync_timing_visible())
        form.addRow(self.timing_toggle)
        form.addRow(self.timing)
        self.profile = QComboBox()
        self.profile.setObjectName("bloodmoon.profile")
        self.profile.addItem("半自动模式", "semi")
        self.profile.addItem("刨地模式", "farm")
        self.profile.addItem("全自动模式", "auto")
        form.addRow("运行模式", self.profile)
        layout.insertWidget(layout.indexOf(self.speed_box), execution)
        self.attack_lead = QSpinBox()
        self.attack_lead.setRange(0, 10000)
        self.attack_lead.setSingleStep(100)
        self.attack_lead.setSuffix(" 毫秒")
        self.attack_lead.setSpecialValueText("关闭提前尝试")
        self.attack_lead.setObjectName("bloodmoon.attack.lead_ms")
        self.attack_lead.setToolTip("开启落地延迟校准时，这是还没有回执样本时使用的落地延迟（发出到服务器处理，按游戏时钟）；"
                                    "关闭校准时就是固定提前量。0 始终关闭提前尝试。")
        timing.addRow("提前量（无样本时）", self.attack_lead)
        self.attack_interval = QSpinBox()
        self.attack_interval.setRange(1, 10000)
        self.attack_interval.setSingleStep(10)
        self.attack_interval.setSuffix(" 毫秒")
        self.attack_interval.setObjectName("bloodmoon.attack.interval_ms")
        self.attack_interval.setToolTip("提前量模式下尝试下一次操作的间隔。加速仍受游戏冷却和自定义间隔限制。")
        timing.addRow("循环间隔", self.attack_interval)
        self.attack_dynamic_lead = QCheckBox("启用动态提前量")
        self.attack_dynamic_lead.setObjectName("bloodmoon.attack.dynamic_lead")
        self.attack_dynamic_lead.setToolTip("开启时使用近10秒平均RTT/2；无样本时使用配置值。关闭时始终使用配置值。切换后立即保存，下次扫描生效。")
        dynamic_row = QHBoxLayout()
        dynamic_row.addWidget(self.attack_dynamic_lead)
        self.attack_latency_status = QLabel("RTT/2：暂无回包样本")
        self.attack_latency_status.setWordWrap(True)
        dynamic_row.addWidget(self.attack_latency_status, 1)
        timing.addRow(dynamic_row)
        self.attack_calibrate = QCheckBox("按服务器回执校准落地延迟，每个可预测事件发两发（推荐）")
        self.attack_calibrate.setObjectName("bloodmoon.attack.calibrate")
        self.attack_calibrate.setToolTip("用挑战受理的开战时刻、加速后的新到达时刻、行军出发时刻测量'发出→服务器处理'的耗时，"
                                         "取最近样本的 10%/90% 分位。第一发在'事件时刻+门槛−低端'发出，第二发隔一个间隔补上上行抖动。"
                                         "开启后上面的 RTT/2 动态提前量不再使用。")
        timing.addRow(self.attack_calibrate)
        self.attack_shot_gap = QSpinBox()
        self.attack_shot_gap.setRange(0, 1000)
        self.attack_shot_gap.setSuffix(" 毫秒")
        self.attack_shot_gap.setSpecialValueText("自动")
        self.attack_shot_gap.setObjectName("bloodmoon.attack.shot_gap_ms")
        self.attack_shot_gap.setToolTip("两发之间的间隔。自动 = 落地延迟高端 − 低端 + 5ms，至少 10ms。")
        timing.addRow("两发间隔", self.attack_shot_gap)
        barrier_row = QHBoxLayout()
        self.attack_barriers = {}
        for key, title, tip in (("barrier_arrival_ms", "到达", "对方或自己到达后多少毫秒服务器开始受理挑战（实测约 0）"),
                                ("barrier_battle_ms", "对战结束", "对战结束后多少毫秒服务器开始受理挑战（实测约 0）"),
                                ("barrier_guard_ms", "守卫结束", "守卫战结束后多少毫秒服务器开始受理挑战（实际结束比标称晚 1～8ms，默认 10）")):
            box = QSpinBox()
            box.setRange(0, 1000)
            box.setSuffix(" ms")
            box.setObjectName(f"bloodmoon.attack.{key}")
            box.setToolTip(tip)
            barrier_row.addWidget(QLabel(title))
            barrier_row.addWidget(box)
            self.attack_barriers[key] = box
        timing.addRow("服务器门槛", barrier_row)
        self.attack_auto_tune = QCheckBox("按挑战记录自动校准门槛")
        self.attack_auto_tune.setObjectName("bloodmoon.attack.auto_tune")
        self.attack_auto_tune.setToolTip("同一事件第一发被拒、第二发被受理时，该类门槛自动 +5ms；第一发连续 10 次中 9 次以上被受理则 −2ms。偏移范围 0～50ms，只在本场有效。")
        timing.addRow(self.attack_auto_tune)
        self.attack_adaptive_shots = QCheckBox("双发试验后自动改单发")
        self.attack_adaptive_shots.setObjectName("bloodmoon.attack.adaptive_shots")
        self.attack_adaptive_shots.setToolTip("每类事件先双发 12 次（只算至少一发被受理的）：第一发受理 ≥90% 改为只发早的一发，"
                                              "≤30% 改为只发晚的一发，其余继续双发。单发连续 3 次被拒或满 5 分钟就回到双发重新试验。行军到达始终双发。")
        timing.addRow(self.attack_adaptive_shots)
        self.attack_form = attack_form
        self.attack_hint = attack_hint = QLabel("首次读取自身战力后填入固定上限，可手动修改。仅挑战低于上限且弱于自己的玩家。")
        attack_hint.setWordWrap(True)
        attack_layout.addWidget(attack_hint)
        attack_layout.addLayout(attack_form)
        self.attack_status = QLabel("未启用")
        self.attack_status.setWordWrap(True)
        attack_layout.addWidget(self.attack_status)
        layout.addWidget(self.attack_box)
        self.auto_box = QGroupBox("全自动")
        auto_layout = QFormLayout(self.auto_box)
        auto_hint = QLabel("自动寻敌、行军、避战、复活，挑战总是开启，按上面的目标胜率挑人。")
        auto_hint.setWordWrap(True)
        auto_layout.addRow(auto_hint)
        self.auto_switches = {}
        for key, title in (("seek", "自动寻敌（按期望击杀÷用时选鼎）"), ("avoid", "自动避战（没人可杀又有打不过的人时撤）"),
                           ("revive", "自动复活（优先等免费倒计时）"),
                           ("speed", "自动加速行军（消耗道具，遵守全局黄金保留线）"),
                           ("storm", "自动强攻（少数强敌守着一群能打过的人时去打，落空就撤）")):
            box = QCheckBox(title)
            box.setObjectName(f"bloodmoon.auto.{key}")
            box.toggled.connect(lambda value, k=key: self._patch({"auto": {k: value}}))
            self.auto_switches[key] = box
            auto_layout.addRow(box)
        self.auto_pill_limit = QSpinBox()
        self.auto_pill_limit.setRange(0, 999)
        self.auto_pill_limit.setSuffix(" 颗")
        self.auto_pill_limit.setObjectName("bloodmoon.auto.pill_limit")
        self.auto_pill_limit.setToolTip("本场血月最多自动吃几颗复活丹（手动吃的也算）。到达上限后转为手动，悬浮窗会出现「+10丹」按钮。")
        auto_layout.addRow("复活丹上限", self.auto_pill_limit)
        self.auto_storm_threats = QSpinBox()
        self.auto_storm_threats.setRange(1, 10)
        self.auto_storm_threats.setSuffix(" 个")
        self.auto_storm_threats.setObjectName("bloodmoon.auto.storm_threats")
        self.auto_storm_threats.setToolTip("节点上打不过的人（含马上飞到的）超过这个数就不强攻。")
        auto_layout.addRow("强攻最多强敌", self.auto_storm_threats)
        self.auto_storm_kills = QSpinBox()
        self.auto_storm_kills.setRange(2, 50)
        self.auto_storm_kills.setSuffix(" 个")
        self.auto_storm_kills.setObjectName("bloodmoon.auto.storm_kills")
        self.auto_storm_kills.setToolTip("节点上能打过的人至少有这么多才强攻。\n"
                                         "先看敌对阴司，再看中立；同类里场上能打过的人多的阴司排前面。需要开着自动寻敌。")
        auto_layout.addRow("强攻至少可杀", self.auto_storm_kills)
        self.auto_min_energy = QSpinBox()
        self.auto_min_energy.setRange(0, 100)
        self.auto_min_energy.setSpecialValueText("不处理")
        self.auto_min_energy.setObjectName("bloodmoon.auto.min_energy")
        self.auto_min_energy.setToolTip("耐力低于这个值、又找不到能打过的人时，立即执行兜底。\n"
                                        "开着自动寻敌时，耐力低于 50 且连续 20 秒找不到能打过的人也会执行兜底；50 以上只提示。")
        auto_layout.addRow("最低耐力", self.auto_min_energy)
        self.auto_low_energy = QComboBox()
        self.auto_low_energy.setObjectName("bloodmoon.auto.low_energy")
        self.auto_low_energy.addItem("主动复活", "rebirth")
        self.auto_low_energy.addItem("撞死（2 步内没有强敌时改为主动复活）", "crash")
        self.auto_low_energy.currentIndexChanged.connect(lambda _i: self._patch({"auto": {"low_energy": self.auto_low_energy.currentData()}}))
        auto_layout.addRow("低耐力兜底", self.auto_low_energy)
        for box, key in ((self.auto_pill_limit, "pill_limit"), (self.auto_min_energy, "min_energy"),
                         (self.auto_storm_threats, "storm_threats"), (self.auto_storm_kills, "storm_kills")):
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value, k=key: self._patch({"auto": {k: int(value)}}))
        self.auto_status = QLabel("未启用")
        self.auto_status.setWordWrap(True)
        auto_layout.addRow("状态", self.auto_status)
        layout.addWidget(self.auto_box)
        self.relations_box = QGroupBox("阴司关系")
        relations_layout = QVBoxLayout(self.relations_box)
        relations_hint = QLabel("上下拖动阴司可改攻打顺序，排在前面的先打；没拖过时敌对在前、中立在后。"
                                "友方不排序，只在低于刨地战力线、且正在刨我方鼎时才打。\n"
                                "当天匹配结果出来后，在游戏里打开血月匹配结果页面，本场对手会自动填到下表，可提前设好友方。"
                                "关系和顺序当天有效，次日自动清空。")
        relations_hint.setWordWrap(True)
        relations_layout.addWidget(relations_hint)
        self.match_status = QLabel(self.MATCH_WAITING)
        self.match_status.setObjectName("bloodmoon.relations.match_status")
        self.match_status.setWordWrap(True)
        relations_layout.addWidget(self.match_status)
        self.relations_tree = LegionTree()
        self.relations_tree.setObjectName("bloodmoon.relations.legions")
        self.relations_tree.setHeaderLabels(["顺序", "阴司", "人数", "关系"])
        self.relations_tree.setToolTip("按住一行上下拖动。顺序用于：自动强攻先找哪一家，以及同一个鼎里先打谁。")
        self.relations_tree.setRootIsDecorated(False)
        self.relations_tree.reordered.connect(self._order_changed)
        relations_layout.addWidget(self.relations_tree)
        self.relation_order_reset = QPushButton("恢复自动顺序")
        self.relation_order_reset.setObjectName("bloodmoon.relations.order_reset")
        self.relation_order_reset.clicked.connect(lambda: self._order_changed([]))
        relations_layout.addWidget(self.relation_order_reset, 0, Qt.AlignmentFlag.AlignLeft)
        self._relation_combos = {}
        self._legion_rows = {}
        self._legion_day = ""    # 列表属于哪一天
        self._match = None       # 最近一次读到的匹配结果
        self._self_legion = ""
        relations_form = QFormLayout()
        self.relation_default = QComboBox()
        self.relation_default.setObjectName("bloodmoon.relations.default")
        self.relation_default.addItem("敌对", "enemy")
        self.relation_default.addItem("中立", "neutral")
        relations_form.addRow("未设置的阴司", self.relation_default)
        self.relation_priority = QComboBox()
        self.relation_priority.setObjectName("bloodmoon.relations.priority")
        self.relation_priority.addItem("加权（中立按权重计）", "weighted")
        self.relation_priority.addItem("严格（先敌对，没有再中立）", "strict")
        relations_form.addRow("敌对与中立", self.relation_priority)
        self.relation_neutral_weight = QSpinBox()
        self.relation_neutral_weight.setRange(0, 100)
        self.relation_neutral_weight.setSuffix(" %")
        self.relation_neutral_weight.setObjectName("bloodmoon.relations.neutral_weight")
        relations_form.addRow("中立权重", self.relation_neutral_weight)
        self.relation_farm_line = QDoubleSpinBox()
        self.relation_farm_line.setDecimals(1)
        self.relation_farm_line.setRange(0, BLOODMOON_POWER_MAX / 10000)
        self.relation_farm_line.setSuffix(" 万")
        self.relation_farm_line.setSingleStep(100)
        self.relation_farm_line.setSpecialValueText("不打友方")
        self.relation_farm_line.setObjectName("bloodmoon.relations.ally_farm_line_wan")
        relations_form.addRow("友方刨地战力线", self.relation_farm_line)
        self.relation_farm_rule = QComboBox()
        self.relation_farm_rule.setObjectName("bloodmoon.relations.ally_farm_rule")
        self.relation_farm_rule.addItem("正在刨我方鼎时才打", "digging")
        self.relation_farm_rule.addItem("刨过我方鼎就一直可打（本场）", "grudge")
        relations_form.addRow("友方刨地者", self.relation_farm_rule)
        self.relation_ally_threat = QCheckBox("友方强者也算威胁（避战）")
        self.relation_ally_threat.setObjectName("bloodmoon.relations.ally_threat")
        relations_form.addRow(self.relation_ally_threat)
        self.relation_ally_cover = QCheckBox("友方已在场的节点降低寻敌优先级")
        self.relation_ally_cover.setObjectName("bloodmoon.relations.ally_cover")
        relations_form.addRow(self.relation_ally_cover)
        relations_layout.addLayout(relations_form)
        layout.addWidget(self.relations_box)
        self.farm_box = QGroupBox("刨地与撤离")
        farm_form = QFormLayout(self.farm_box)
        self.farm_switches = {}
        for key, title in (("enabled", "自动刨地"), ("escape", "自动撤离"), ("mark", "边界鼎安全标注")):
            switch = QCheckBox(title)
            switch.setObjectName("bloodmoon.farm." + key)
            switch.toggled.connect(lambda on, k=key: self._patch({"farm": {k: on}}))
            self.farm_switches[key] = switch
            farm_form.addRow(switch)
        self.reserve = QSpinBox()
        self.reserve.setRange(0, 60000)
        self.reserve.setSuffix(" 毫秒")
        self.reserve.setKeyboardTracking(False)
        self.reserve.setObjectName("bloodmoon.farm.reserve_ms")
        self.reserve.valueChanged.connect(lambda v: self._patch({"farm": {"reserve_ms": v}}))
        farm_form.addRow("撤离预留时间", self.reserve)
        hint = QLabel("仅攻击守卫。遇敌驻守或来不及再打一场时撤离，关闭自撤则暂停。边界标注只按敌我战力判断。")
        hint.setWordWrap(True)
        farm_form.addRow(hint)
        self.farm_status = QLabel()
        self.farm_status.setWordWrap(True)
        farm_form.addRow(self.farm_status)
        layout.addWidget(self.farm_box)
        self.profile.currentIndexChanged.connect(lambda _: self._patch({"profile": self.profile.currentData()}))
        self.tools_toggle = QCheckBox("展开通用设置、探测与录制")
        layout.addWidget(self.tools_toggle)
        layout.addWidget(self.record_box)
        layout.addWidget(self.probe_box)

        self.mark_box = QGroupBox("隐匿玩家头像与行军路线")
        mark_layout = QVBoxLayout(self.mark_box)
        mark_layout.addWidget(self.sub_switches['stealth_mark'])
        mark_note = QLabel("使用已同步的行军数据，显示隐匿玩家的队列头像、行军动画和路线。"
                           "关闭血月功能后恢复游戏原来的显示规则；尚在行军的目标不会因此变为可挑战目标。")
        mark_note.setWordWrap(True)
        mark_layout.addWidget(mark_note)
        layout.addWidget(self.mark_box)

        self.hp_box = QGroupBox("当前血量与换鬼仆测试")
        hp_layout = QVBoxLayout(self.hp_box)
        hp_layout.addWidget(self.sub_switches['hp_forecast'])
        hp_note = QLabel("悬浮窗始终显示自己的当前血量，也就是下一场的开局血量，已按耐力折算上限。"
                         "红色：不超过 50%；黄色：超过 50%，但第一次天雷后可能跌破；≤ 表示还没校准，只知道不会更高。\n"
                         "开启测试后，悬浮窗多一个「换玄冥／换回」按钮：点一次，就在血月地图里打开鬼仆页换一次阵眼。"
                         "换的是全局出战鬼仆，其它玩法也会跟着变，测完记得换回。"
                         "战后在游戏里点开自己的血月回放，下面会列出那一局实际上场的鬼仆。")
        hp_note.setWordWrap(True)
        hp_layout.addWidget(hp_note)
        self.hp_records = QPlainTextEdit()
        self.hp_records.setReadOnly(True)
        self.hp_records.setMaximumBlockCount(200)
        self.hp_records.setMinimumHeight(110)
        self.hp_records.setMaximumHeight(200)
        self.hp_records.setPlaceholderText("还没有对局记录")
        hp_layout.addWidget(self.hp_records)
        layout.addWidget(self.hp_box)
        for group in (self.mark_box, self.record_box, self.probe_box):
            group.hide()
            self.tools_toggle.toggled.connect(group.setVisible)

        self.voice_box = QGroupBox("语音辅助")
        voice_layout = QVBoxLayout(self.voice_box)
        voice_layout.addWidget(self.sub_switches['voice_assist'])
        # 语音辅助已永久停用：不再显示。
        self.voice_box.hide()

        bottom = QHBoxLayout()
        self.diagnose_button = QPushButton("诊断当前战场数据")
        self.reset_button = QPushButton("复位（清除结果未知状态）")
        bottom.addWidget(self.diagnose_button)
        bottom.addWidget(self.reset_button)
        layout.addLayout(bottom)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch()
        scroll.setWidget(content)
        self._status_config = {}
        self.set_ready(False)
        self.enabled.toggled.connect(lambda value: self._patch({"enabled": value}))
        self.attack_mode.currentIndexChanged.connect(lambda _index: self._patch({"attack": {"mode": self.attack_mode.currentData()}}))
        self.attack_dynamic_lead.toggled.connect(lambda value: self._patch({"attack": {"dynamic_lead": value}}))
        self.attack_calibrate.toggled.connect(lambda value: self._patch({"attack": {"calibrate": value}}))
        self.attack_auto_tune.toggled.connect(lambda value: self._patch({"attack": {"auto_tune": value}}))
        self.attack_adaptive_shots.toggled.connect(lambda value: self._patch({"attack": {"adaptive_shots": value}}))
        for combo, key in ((self.relation_default, "default"), (self.relation_priority, "priority"),
                           (self.relation_farm_rule, "ally_farm_rule")):
            combo.currentIndexChanged.connect(lambda _i, c=combo, k=key: self._patch({"relations": {k: c.currentData()}}))
        self.relation_ally_threat.toggled.connect(lambda value: self._patch({"relations": {"ally_threat": value}}))
        self.relation_ally_cover.toggled.connect(lambda value: self._patch({"relations": {"ally_cover": value}}))
        for box, key in ((self.relation_neutral_weight, "neutral_weight"), (self.relation_farm_line, "ally_farm_line_wan")):
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value, k=key: self._patch({"relations": {k: value if k != "neutral_weight" else int(value)}}))
        self.attack_lowest_first.toggled.connect(lambda value: self._patch({"attack": {"lowest_power_first": value}}))
        self.probe_start.clicked.connect(lambda: self.probe_requested.emit(True))
        self.probe_stop.clicked.connect(lambda: self.probe_requested.emit(False))
        self.diagnose_button.clicked.connect(self.diagnose_requested.emit)
        self.strike_clear.clicked.connect(self.target_clear_requested.emit)
        self.reset_button.clicked.connect(self.reset_requested.emit)
        # 参数即改即存：数值框只在回车、方向键或失焦时提交，避免输入中途的半截数字被保存。
        for widget, patch in ((self.probe_refresh, self._probe_patch), (self.probe_top, self._probe_patch),
                              (self.speed_interval, self._speed_patch),
                              (self.attack_limit, self._attack_patch), (self.attack_lead, self._attack_patch),
                              (self.attack_interval, self._attack_patch), (self.attack_shot_gap, self._attack_patch),
                              (self.attack_win_rate, self._attack_patch),
                              *((box, self._attack_patch) for box in self.attack_barriers.values())):
            widget.setKeyboardTracking(False)
            widget.valueChanged.connect(lambda _value, fn=patch: self._save(fn))
        store.changed.connect(self.sync)
        self.sync(store.snapshot())
        self.refresh_recordings()

    def _build_record_box(self) -> QGroupBox:
        box = QGroupBox("录制本场血月（只读，战后生成回放网页）")
        layout = QVBoxLayout(box)
        self.record_enabled = QCheckBox("进入血月战场时自动录制整场")
        self.record_enabled.setObjectName("bloodmoon.recording.enabled")
        self.record_enabled.setToolTip("原样保存游戏收到的战场数据（开场整帧、每个差量包、定时关键帧和地图几何），"
                                       "离开战场后在 logs/season_recordings/ 生成回放网页。不受血月总开关控制，不发任何请求。")
        layout.addWidget(self.record_enabled)
        self.record_status = QLabel("未开启录制")
        self.record_status.setWordWrap(True)
        layout.addWidget(self.record_status)
        self.record_list = QTreeWidget()
        self.record_list.setHeaderLabels(["录制场次", "时长", "保存时间"])
        self.record_list.setRootIsDecorated(False)
        self.record_list.setMinimumHeight(110)
        self.record_list.setMaximumHeight(220)
        self.record_list.setColumnWidth(0, 360)
        layout.addWidget(self.record_list)
        row = QHBoxLayout()
        self.record_open = QPushButton("打开回放")
        self.record_rebuild = QPushButton("重新生成回放")
        self.record_folder = QPushButton("打开录制文件夹")
        self.record_refresh = QPushButton("刷新")
        for button in (self.record_open, self.record_rebuild, self.record_folder, self.record_refresh):
            row.addWidget(button)
        layout.addLayout(row)
        self.record_enabled.toggled.connect(lambda on: self._patch({'recording': {'enabled': on}}))
        self.record_list.itemDoubleClicked.connect(lambda *_: self._open_recording())
        self.record_list.currentItemChanged.connect(lambda *_: self._recording_selected())
        self.record_open.clicked.connect(self._open_recording)
        self.record_rebuild.clicked.connect(self._rebuild_recording)
        self.record_folder.clicked.connect(self._open_record_folder)
        self.record_refresh.clicked.connect(self.refresh_recordings)
        return box

    def _selected_recording(self):
        item = self.record_list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None

    def _recording_selected(self):
        row = self._selected_recording()
        self.record_open.setEnabled(bool(row and row['done']))
        self.record_rebuild.setEnabled(bool(row))

    def refresh_recordings(self):
        from .season_recording import list_recordings
        current = self._selected_recording()
        self.record_list.clear()
        for row in list_recordings():
            duration = row.get('duration')
            span = f"{int(duration // 60)}分{int(duration % 60)}秒" if duration else ''
            title = row['title'] if row['done'] else f"{row['title']}（未生成回放）"
            item = QTreeWidgetItem([title, span, row['saved']])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            item.setToolTip(0, str(row['folder']))
            self.record_list.addTopLevelItem(item)
            if current and row['folder'] == current['folder']:
                self.record_list.setCurrentItem(item)
        self._recording_selected()

    def _open_path(self, path) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        path = Path(path)
        if not path.exists():
            self.message.setText(f"文件不存在：{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _open_recording(self):
        row = self._selected_recording()
        if row and row['done']:
            self._open_path(row['html'])

    def _rebuild_recording(self):
        row = self._selected_recording()
        if row:
            self.set_recording_message(f"正在生成回放：{row['folder']}")
            self.rebuild_requested.emit(row['folder'])

    def _open_record_folder(self):
        from .season_recording import RECORD_DIR
        row = self._selected_recording()
        folder = row['folder'] if row else RECORD_DIR
        Path(folder).mkdir(parents=True, exist_ok=True)
        self._open_path(folder)

    def set_recording_message(self, text: str) -> None:
        self.record_status.setText(text)

    def set_recording_status(self, status: dict) -> None:
        self._recording_status = status if isinstance(status, dict) else None
        if not self._recording_status:
            return
        session = status.get('session') or {}
        if status.get('recording'):
            text = (f"录制中：战场 {session.get('warId') or '?'}，地图几何{'已取到' if session.get('geometry') else '等待加载'}；"
                    f"游戏内待取 {status.get('buffered', 0)} 条")
        elif status.get('enabled'):
            text = "录制已开启：等待进入血月战场"
        else:
            text = "未开启录制"
        if status.get('dropped'):
            text += f"；缓冲满丢弃 {status['dropped']} 条（已补关键帧）"
        if status.get('lastError'):
            text += f"；最近异常：{(status['lastError'] or {}).get('where')}"
        self.record_status.setText(text)
        self._update_status_bar()

    def _patch(self, patch: dict) -> None:
        try:
            self.store.set_bloodmoon(patch)
            self.message.setText("开关已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def _save(self, patch) -> None:
        try:
            self.store.set_bloodmoon(patch())
            self.message.setText("参数已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def _probe_patch(self) -> dict:
        return {"flag_probe": {"refresh_seconds": self.probe_refresh.value(), "top_members": self.probe_top.value()}}

    def _toggle_action(self, key, on):
        if key == "speed_up" and self.profile.currentData() == "farm":
            self._patch({"farm": {"march": on}})
        else:
            self._patch({key: {"enabled": on}})

    def _speed_patch(self) -> dict:
        key = "farm" if self.profile.currentData() == "farm" else "speed_up"
        return {key: {"interval_seconds": self.speed_interval.value()}}

    def _attack_patch(self) -> dict:
        return {"attack": {"power_ratio": 100, "power_limit": min(BLOODMOON_POWER_MAX, int(Decimal(str(self.attack_limit.value())) * 10000)),
                           "max_battles": 0, "wait_seconds": 0,
                           "lowest_power_first": self.attack_lowest_first.isChecked(),
                           "mode": self.attack_mode.currentData(),
                           "dynamic_lead": self.attack_dynamic_lead.isChecked(),
                           "interval_ms": self.attack_interval.value(),
                           "lead_ms": self.attack_lead.value(),
                           "calibrate": self.attack_calibrate.isChecked(),
                           "win_rate": self.attack_win_rate.value(),
                           "auto_tune": self.attack_auto_tune.isChecked(),
                           "adaptive_shots": self.attack_adaptive_shots.isChecked(),
                           "shot_gap_ms": self.attack_shot_gap.value(),
                           **{key: box.value() for key, box in self.attack_barriers.items()}}}

    TARGET_HINT = "主攻：未设置（地图上双击鼎设为主攻，立即前往，之后优先打它附近的鼎；再双击取消。要强攻再点鼎上的「设为强攻」或悬浮窗的「强攻」）"

    def set_targets(self, target, strike) -> None:
        """显示双击设定的主攻，以及挂在它上面的强攻。"""
        if target:
            text = (f"主攻：({target.get('x')},{target.get('y')})"
                    + ("，★强攻中（点鼎上「取消强攻」或悬浮窗「停攻」只取消强攻）" if strike else "（点鼎上「设为强攻」或悬浮窗「强攻」可强攻）"))
        else:
            text = self.TARGET_HINT
        if self.strike_label.text() != text:
            self.strike_label.setText(text)
        self.strike_clear.setEnabled(bool(target or strike))

    RELATION_NAMES = (("敌对", "enemy"), ("中立", "neutral"), ("友方", "ally"))

    MATCH_WAITING = "今日对手：还没读到，请在游戏里打开血月匹配结果页面"

    def set_match(self, match: dict) -> bool:
        """填入匹配结果页面里的对手阴司；换了一场就换掉整张表。返回内容是否有变化。"""
        if match == self._match or match.get("day") != beijing_today() or not match.get("rows"):
            return False
        previous = self._match or {}
        if any(previous.get(key) != match.get(key) for key in ("day", "bTimeId", "selfId")):
            self._legion_rows.clear()
        self._match = match
        self._self_legion = str(match.get("selfId") or "")
        self.set_legions(match["rows"])
        self._prune_legions()
        self.match_status.setText(f"今日对手：{len(match['rows'])} 个阴司（来自匹配结果，{match['day']} 当天有效）")
        return True

    def expire_legions(self, cleared: bool = False) -> None:
        """过了当天，昨天的对手不再留在表里；cleared 表示保存的关系刚因过期被清空。"""
        if cleared or self._legion_day and self._legion_day != beijing_today():
            self._legion_rows.clear()
            self._legion_day, self._match = "", None
            self.match_status.setText(self.MATCH_WAITING)
            self._prune_legions()

    def _prune_legions(self) -> None:
        saved = active_relations((self._status_config or {}).get("relations"))["legions"]
        for lid in [key for key in self._relation_combos if key not in self._legion_rows and key not in saved]:
            combo = self._relation_combos.pop(lid)
            self.relations_tree.takeTopLevelItem(self.relations_tree.indexOfTopLevelItem(combo.item))

    def set_legions(self, legions) -> None:
        """合并阴司（id、名称、人数）进关系表：来自匹配结果，或进入血月后游戏端上报的地图数据。"""
        changed = False
        if legions:
            self._legion_day = beijing_today()
        for row in legions or []:
            lid = str(int(row.get("id") or 0))
            if lid in ("0", self._self_legion):
                continue
            info = (str(row.get("name") or ""), int(row.get("members") or 0))
            if self._legion_rows.get(lid) != info:
                self._legion_rows[lid] = info
                changed = True
        if changed:
            self._sync_relations((self._status_config or {}).get("relations") or {})

    def _relation_changed(self, lid: str, combo) -> None:
        relations = active_relations((self._status_config or {}).get("relations"))
        legions = relations["legions"]
        value = combo.currentData()
        if value == relations.get("default", "enemy"):
            legions.pop(lid, None)
        else:
            legions[lid] = value
        self._patch({"relations": {"legions": legions, "order": relations["order"],
                                   "legions_day": beijing_today() if legions or relations["order"] else ""}})

    def _order_changed(self, order: list) -> None:
        legions = active_relations((self._status_config or {}).get("relations"))["legions"]
        self._patch({"relations": {"legions": legions, "order": list(order), "legions_day": beijing_today() if legions or order else ""}})

    def _sync_relations(self, relations: dict) -> None:
        active = active_relations(relations)
        legions, order = active["legions"], active["order"]
        default = relations.get("default", "enemy")
        for combo, key, fallback in ((self.relation_default, "default", "enemy"), (self.relation_priority, "priority", "weighted"),
                                     (self.relation_farm_rule, "ally_farm_rule", "digging")):
            with QSignalBlocker(combo):
                combo.setCurrentIndex(max(0, combo.findData(relations.get(key, fallback))))
        set_checked(self.relation_ally_threat, bool(relations.get("ally_threat", False)))
        set_checked(self.relation_ally_cover, bool(relations.get("ally_cover", True)))
        for box, value in ((self.relation_neutral_weight, relations.get("neutral_weight", 50)),
                           (self.relation_farm_line, relations.get("ally_farm_line_wan", 0))):
            if box.value() != value:
                with QSignalBlocker(box):
                    box.setValue(value)
        # 拖过的按拖的顺序，其余敌对、中立依次接在后面，友方垫底不排序。
        kind = lambda lid: ("enemy", "neutral", "ally").index(legions.get(lid, default))
        ids = sorted(set(self._legion_rows) | set(legions),
                     key=lambda lid: (kind(lid) == 2, order.index(lid) if lid in order else len(order), kind(lid), int(lid)))
        tree = self.relations_tree
        shown = [tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole) for i in range(tree.topLevelItemCount())]
        if shown != [lid for lid in ids if lid in self._relation_combos]:
            tree.clear()
            self._relation_combos.clear()
        self.relation_order_reset.setEnabled(bool(order))
        for lid in ids:
            name, members = self._legion_rows.get(lid, ("", 0))
            combo = self._relation_combos.get(lid)
            if combo is None:
                item = QTreeWidgetItem(["", "", "", ""])
                item.setData(0, Qt.ItemDataRole.UserRole, lid)
                tree.insertTopLevelItem(ids.index(lid), item)
                combo = QComboBox()
                for title, value in self.RELATION_NAMES:
                    combo.addItem(title, value)
                combo.setObjectName(f"bloodmoon.relations.legion.{lid}")
                tree.setItemWidget(item, 3, combo)
                combo.currentIndexChanged.connect(lambda _i, k=lid, c=combo: self._relation_changed(k, c))
                combo.item = item
                self._relation_combos[lid] = combo
            ally = kind(lid) == 2
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            combo.item.setFlags(flags if ally else flags | Qt.ItemFlag.ItemIsDragEnabled)
            combo.item.setText(0, "不排序" if ally else f"≡ {ids.index(lid) + 1}" if lid in order else "≡ 自动")
            combo.item.setText(1, name or f"阴司#{lid}")
            combo.item.setText(2, str(members) if members else "")
            with QSignalBlocker(combo):
                combo.setCurrentIndex(max(0, combo.findData(legions.get(lid, default))))

    def sync(self, state):
        bloodmoon = state.get("bloodmoon") or {}
        self._status_config = bloodmoon
        set_checked(self.record_enabled, bool((bloodmoon.get('recording') or {}).get('enabled')))
        farm = bloodmoon.get("farm") or {}
        farming = bloodmoon.get("profile") == "farm"
        with QSignalBlocker(self.profile):
            self.profile.setCurrentIndex(max(0, self.profile.findData(bloodmoon.get("profile", "semi"))))
        auto = bloodmoon.get("auto") or {}
        self.auto_box.setVisible(bloodmoon.get("profile") == "auto")
        # 全自动总是挑战、按胜率挑人、加速有自己的开关，只留目标胜率。
        full_auto = bloodmoon.get("profile") == "auto"
        self.speed_box.setVisible(not full_auto)
        self.sub_switches["attack"].setVisible(not full_auto)
        self.attack_hint.setVisible(not full_auto)
        self.attack_form.setRowVisible(self.attack_limit, not full_auto)
        self.attack_form.setRowVisible(self.attack_lowest_first, not full_auto)
        self.relations_box.setVisible(not farming)  # 半自动和全自动挑人都用，刨地只打守卫
        for key, box in self.auto_switches.items():
            set_checked(box, bool(auto.get(key, True)))
        for box, value in ((self.auto_pill_limit, auto.get("pill_limit", 10)), (self.auto_min_energy, auto.get("min_energy", 30)),
                           (self.auto_storm_threats, auto.get("storm_threats", 2)), (self.auto_storm_kills, auto.get("storm_kills", 4))):
            if box.value() != value:
                with QSignalBlocker(box):
                    box.setValue(int(value))
        with QSignalBlocker(self.auto_low_energy):
            self.auto_low_energy.setCurrentIndex(max(0, self.auto_low_energy.findData(auto.get("low_energy", "rebirth"))))
        self.attack_box.setVisible(not farming)
        self.farm_box.setVisible(farming)
        for key, switch in self.farm_switches.items():
            set_checked(switch, bool(farm.get(key)))
        with QSignalBlocker(self.reserve):
            self.reserve.setValue(farm.get("reserve_ms", 1000))
        for key, box in self.sub_switches.items():
            if farming and key == "speed_up":
                set_checked(box, bool(farm.get("march")))
                continue
            set_checked(box, bool((bloodmoon.get(key) or {}).get('enabled')))
        probe = bloodmoon.get("flag_probe") or {}
        speed = farm if farming else bloodmoon.get("speed_up") or {}
        attack = bloodmoon.get("attack") or {}
        blocker = QSignalBlocker(self.attack_mode)
        self.attack_mode.setCurrentIndex(max(0, self.attack_mode.findData(attack.get("mode", "event"))))
        del blocker
        event_mode = self.attack_mode.currentData() == "event"
        self._sync_timing_visible()
        self.execution_hint.setText("监听游戏事件，通过界面点击执行行军、挑战、刨地和撤离。" if event_mode else
                                    "预判抵达、冷却和战斗结束时间，按间隔直接请求。")
        calibrate = bool(attack.get("calibrate", True))
        for widget in (self.attack_lead, self.attack_interval, self.attack_calibrate):
            widget.setEnabled(not event_mode)
        self.attack_dynamic_lead.setEnabled(not event_mode and not calibrate)
        for widget in (self.attack_shot_gap, *self.attack_barriers.values()):
            widget.setEnabled(not event_mode and calibrate)
        set_checked(self.attack_dynamic_lead, bool(attack.get("dynamic_lead", False)))
        set_checked(self.attack_calibrate, calibrate)
        set_checked(self.attack_auto_tune, bool(attack.get("auto_tune", True)))
        set_checked(self.attack_adaptive_shots, bool(attack.get("adaptive_shots", True)))
        for widget in (self.attack_auto_tune, self.attack_adaptive_shots):
            widget.setEnabled(not event_mode and calibrate)
        self._sync_relations(bloodmoon.get("relations") or {})
        set_checked(self.attack_lowest_first, bool(attack.get("lowest_power_first", False)))
        set_checked(self.enabled, bool(bloodmoon.get("enabled")))
        interval = float(speed.get("interval_seconds", 0))
        if self.speed_interval.value() != interval:
            blocker = QSignalBlocker(self.speed_interval)
            self.speed_interval.setValue(interval)
            del blocker
        limit_wan = attack.get('power_limit', 0) / 10000
        if self.attack_limit.value() != limit_wan:
            blocker = QSignalBlocker(self.attack_limit)
            self.attack_limit.setValue(limit_wan)
            del blocker
        for widget, value in ((self.probe_refresh, probe.get("refresh_seconds", 5)),
                              (self.probe_top, probe.get("top_members", 3)),
                              (self.attack_lead, attack.get("lead_ms", 200)),
                              (self.attack_interval, attack.get("interval_ms", 200)),
                              (self.attack_shot_gap, attack.get("shot_gap_ms", 0)),
                              (self.attack_win_rate, attack.get("win_rate", 95)),
                              *((box, attack.get(key, 10 if key == "barrier_guard_ms" else 0))
                                for key, box in self.attack_barriers.items())):
            if widget.value() != value:
                blocker = QSignalBlocker(widget)
                widget.setValue(int(value))
                del blocker
        self.set_ready(getattr(self, '_ready', False))

    def _sync_timing_visible(self) -> None:
        """提前量设置默认折叠；UI触发模式用不到，连折叠开关也不显示。"""
        predictive = self.attack_mode.currentData() != "event"
        self.timing_toggle.setVisible(predictive)
        self.timing.setVisible(predictive and self.timing_toggle.isChecked())

    def set_ready(self, ready: bool) -> None:
        """游戏与插件未就绪时，除总开关外一律禁用。"""
        for widget in (self.diagnose_button, self.reset_button):
            widget.setEnabled(bool(ready))
        self._ready = bool(ready)
        master = bool(self._status_config.get('enabled'))
        active = bool(ready) and master
        self.probe_start.setEnabled(active and not getattr(self, '_probe_running', False))
        self.probe_stop.setEnabled(bool(ready) and getattr(self, '_probe_running', False))
        if not ready:
            self.probe_stop.setEnabled(False)
        self._update_status_bar()

    def _update_status_bar(self) -> None:
        bloodmoon = self._status_config
        master, ready = bool(bloodmoon.get('enabled')), getattr(self, '_ready', False)
        names = {'speed_up': '赶路', 'attack': '挑战', 'stealth_mark': '隐匿标注', 'voice_assist': '语音', 'hp_forecast': '换鬼仆测试'}
        running = [names[key] for key, _title in self.SUB_SWITCHES
                   if key != 'voice_assist' and (bloodmoon.get(key) or {}).get('enabled')]
        if bloodmoon.get("profile") == "farm":
            running = [title for k, title in (("march", "行军"), ("enabled", "刨地"), ("escape", "自撤"), ("mark", "边界标注"))
                       if bloodmoon["farm"].get(k)] + [v for v in running if v in ("隐匿标注", "换鬼仆测试")]
        elif bloodmoon.get("profile") == "auto":
            auto = bloodmoon.get("auto") or {}
            running = ["挑战"] + [title for k, title in (("seek", "寻敌"), ("avoid", "避战"), ("revive", "复活"), ("speed", "加速"), ("storm", "强攻"))
                                 if auto.get(k)] + [v for v in running if v in ("隐匿标注", "换鬼仆测试")]
        if getattr(self, '_probe_running', False):
            running.insert(0, '战旗探测')
        if not master:
            text = '总开关已关闭：全部血月功能暂停'
        elif not ready:
            text = '总开关已开启：等待游戏与插件就绪'
        else:
            text = '总开关已开启：按各子功能开关运行' + ('（' + '、'.join(running) + '）' if running else '（未开启任何子功能）')
        status = self._recording_status or {}
        if status.get('recording'):
            text += ' · 正在录制'
        elif (bloodmoon.get('recording') or {}).get('enabled'):
            text += ' · 录制待命'
        if self.master_status.text() != text:
            self.master_status.setText(text)

    def set_probe_running(self, running: bool) -> None:
        self._probe_running = bool(running)
        self.set_ready(getattr(self, '_ready', False))
        if not running:
            self.probe_subject.setText("已停止探测")

    def set_flags(self, rows: list, subject: str) -> None:
        """按阴司重建列表：阴司那一行带前三成员的战旗摘要，展开才是全部成员（战力降序）。"""
        self.probe_subject.setText(subject)
        scroll = self.probe_tree.verticalScrollBar().value()
        expanded = {item.text(0) for item in self._top_items() if item.isExpanded()}
        self.probe_tree.clear()
        for group in rows or []:
            members = sorted(group.get("members", []) or [], key=lambda m: int(m.get("_power", m.get("power")) or 0), reverse=True)
            top_count = int((self.store.snapshot().get('bloodmoon') or {}).get('flag_probe', {}).get('top_members', 3))
            summary = "\n".join(f"{m.get('name') or '?'}·{m.get('flag') or '?'}  战力 {m.get('power') or '未知'}" for m in members[:top_count])
            top = QTreeWidgetItem([str(group.get("title") or "未命名阴司"),
                                   str(group.get("power") or ""), summary,
                                   "展开看全部" if members else str(group.get("note") or "")])
            for member in members:
                top.addChild(self._member_item(member))
            self.probe_tree.addTopLevelItem(top)
            if group.get("title") in expanded:
                top.setExpanded(True)
        self.probe_tree.resizeColumnToContents(0)
        self.probe_tree.verticalScrollBar().setValue(scroll)

    def _top_items(self):
        root = self.probe_tree.invisibleRootItem()
        return [root.child(index) for index in range(root.childCount())]

    @staticmethod
    def _member_item(member: dict) -> QTreeWidgetItem:
        return QTreeWidgetItem([str(member.get("name") or member.get("roleId") or "?"),
                                str(member.get("power") or ""), str(member.get("flag") or ""),
                                str(member.get("note") or "")])

    def set_speed_status(self, text: str) -> None:
        self.speed_status.setText(text)

    def add_hp_record(self, text: str) -> None:
        self.hp_records.appendPlainText(text)

    def set_attack_status(self, text: str) -> None:
        self.attack_status.setText(text)
        self.farm_status.setText(text)

    def set_message(self, text: str) -> None:
        self.message.setText(text)


class DebugPanel(QWidget):
    open_requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("调试信息"))
        note = QLabel("内部CDP调试服务接入后显示实际页面链接；只有点击按钮才打开Chrome。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.link = QLineEdit()
        self.link.setReadOnly(True)
        self.link.setPlaceholderText("暂无调试页面链接")
        layout.addWidget(self.link)
        self.open_button = QPushButton("用 Chrome 打开调试页面")
        self.open_button.setEnabled(False)
        layout.addWidget(self.open_button)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch()
        self.open_button.clicked.connect(self.open_requested.emit)


class DamagePanel(QWidget):
    """PVP伤害分析：进战斗自动采集，面板显示基础信息与分数，按钮跳转浏览器看完整图表。"""

    refresh_requested = Signal()
    reset_requested = Signal()
    debug_requested = Signal()
    perf_requested = Signal()
    open_report_requested = Signal()

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        heading = QLabel("PVP伤害分析")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        note = QLabel("进入 PVP 对局自动采集我方与敌方两个 World 的伤害，战斗结束后在 logs/damage_reports/ 保存对局数据与 HTML 报告。"
                      "当前完整支持的是好友切磋：它可以随便打，也可以直接点「跳过战斗」。"
                      "斗法／血月也能采，但它们的跳过走服务端结算，会丢数据——下面那行提示会说明当前模式。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.enabled = QCheckBox("启用自动采集")
        self.enabled.setObjectName("damage.enabled")
        layout.addWidget(self.enabled)
        self.auto_csv = QCheckBox("同时导出逐条事件 CSV")
        self.auto_csv.setObjectName("damage.auto_csv")
        layout.addWidget(self.auto_csv)

        self.status = QLabel("等待游戏与插件就绪")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("panelHint")
        layout.addWidget(self.hint)

        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText("打完一场 PVP 后这里显示分数与双方伤害拆解")
        layout.addWidget(self.summary, 1)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("立即取一次")
        self.reset_button = QPushButton("清空重采")
        self.debug_button = QPushButton("诊断")
        self.perf_button = QPushButton("性能采样60秒")
        self.open_button = QPushButton("打开图表报告")
        for button in (self.refresh_button, self.reset_button, self.debug_button, self.perf_button, self.open_button):
            buttons.addWidget(button)
        for button in (self.refresh_button, self.reset_button, self.debug_button, self.perf_button):
            button.setEnabled(False)
        layout.addLayout(buttons)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        history_heading = QHBoxLayout()
        history_heading.addWidget(QLabel("历史报告（双击打开）"))
        self.history_refresh_button = QPushButton("刷新历史")
        history_heading.addWidget(self.history_refresh_button)
        layout.addLayout(history_heading)
        self.report_history = QTreeWidget()
        self.report_history.setHeaderLabels(["对局报告", "保存时间"])
        self.report_history.setRootIsDecorated(False)
        self.report_history.setMinimumHeight(130)
        self.report_history.setMaximumHeight(260)
        self.report_history.setColumnWidth(0, 360)
        layout.addWidget(self.report_history)
        self._report_path = None
        self._report_dir = Path('logs') / 'damage_reports'
        self.open_button.setEnabled(False)
        self.history_refresh_button.clicked.connect(lambda: self.refresh_report_history())
        self.report_history.currentItemChanged.connect(self._history_selected)
        self.report_history.itemDoubleClicked.connect(lambda *_: self.open_report_requested.emit())
        self.enabled.toggled.connect(lambda value: self._flag("enabled", value))
        self.auto_csv.toggled.connect(lambda value: self._flag("auto_csv", value))
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.reset_button.clicked.connect(self.reset_requested.emit)
        self.debug_button.clicked.connect(self.debug_requested.emit)
        self.perf_button.clicked.connect(self.perf_requested.emit)
        self.open_button.clicked.connect(self.open_report_requested.emit)
        store.changed.connect(self.sync)
        self.sync(store.snapshot())

    def _flag(self, key, value):
        try:
            self.store.set_damage({key: value})
            self.message.setText("开关已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def sync(self, state):
        damage = state.get("damage") or {}
        set_checked(self.enabled, bool(damage.get("enabled")))
        set_checked(self.auto_csv, bool(damage.get("auto_csv")))

    def set_ready(self, ready: bool):
        for button in (self.refresh_button, self.reset_button, self.debug_button, self.perf_button):
            button.setEnabled(bool(ready))

    def set_status(self, text: str):
        self.status.setText(text)

    def set_hint(self, text: str):
        self.hint.setText(text)

    def set_summary(self, text: str):
        self.summary.setPlainText(text)

    def set_report_path(self, path):
        self._report_path = Path(path) if path else None
        self.open_button.setEnabled(self._report_path is not None and self._report_path.exists())
        if self._report_path is not None:
            self.message.setText(f"报告：{self._report_path}")


    def set_report_directory(self, directory):
        self._report_dir = Path(directory)
        self.refresh_report_history()

    def refresh_report_history(self, preferred=None):
        selected = Path(preferred) if preferred else self._report_path
        try:
            candidates = list(self._report_dir.glob('*.html'))
            # 兼容原先 logs 下的报告，新报告使用独立目录。
            if self._report_dir.name == 'damage_reports':
                candidates.extend(self._report_dir.parent.glob('damage_curve_*.html'))
            reports = sorted(((path.stat().st_mtime, path) for path in candidates if path.is_file()),
                             key=lambda item: (item[0], item[1].name), reverse=True)
        except OSError as exc:
            self.message.setText(f"读取历史报告失败：{exc}")
            return
        blocker = QSignalBlocker(self.report_history)
        self.report_history.clear()
        chosen = None
        for modified, path in reports:
            item = QTreeWidgetItem([path.stem, datetime.fromtimestamp(modified).strftime('%Y-%m-%d %H:%M:%S')])
            item.setData(0, Qt.UserRole, str(path))
            item.setToolTip(0, str(path.resolve()))
            self.report_history.addTopLevelItem(item)
            if selected and path.resolve() == selected.resolve():
                chosen = item
        if chosen is None and self.report_history.topLevelItemCount():
            chosen = self.report_history.topLevelItem(0)
        if chosen is not None:
            self.report_history.setCurrentItem(chosen)
        del blocker
        self._history_selected(chosen, None)

    def _history_selected(self, current, previous):
        self.set_report_path(current.data(0, Qt.UserRole) if current is not None else None)


class DesirePanel(QWidget):
    """三尸自动合成：手动点开始跑一批，随时停止；每次合成落一行日志，可生成离线 HTML 报告。

    策略是从最低品质档开始两两合成，某品质连续失败到上限就把材料品质升一档；
    材料品质超过「最高材料品质」就停止。品质名称以游戏内真名为准，连不上时显示兜底名。
    """

    start_requested = Signal()
    native_requested = Signal()
    stop_requested = Signal()
    report_requested = Signal()
    probe_requested = Signal()
    open_report_requested = Signal()

    KIND_ITEMS = tuple((name, kind) for kind, name in KIND_NAMES.items())
    QUALITY_FALLBACK = {1: "白", 2: "蓝", 3: "紫", 4: "橙", 5: "红", 6: "黑金", 7: "幻彩", 8: "轮回"}

    def __init__(self, store: PluginConfigStore):
        super().__init__()
        self.store = store
        self._report_path = None
        self._quality_names = dict(self.QUALITY_FALLBACK)
        # 窗口放不下时滚动，不能让布局把输入框压扁。
        # 标题留在滚动区外：「自动读取库存」开关由 polling_controls 插在标题后面。
        outer = QVBoxLayout(self)
        heading = QLabel("三尸自动合成")
        heading.setObjectName("panelTitle")
        outer.addWidget(heading)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll)
        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        note = QLabel("从最低的、凑得出一对的品质档开始两两合成，某品质连续失败到上限就把材料品质升一档；"
                      "「起始材料品质」这一档用游戏的「一键放入」，不限三尸种类；"
                      "再往上只用所选种类，同一档里先用「凡」当材料，本档最后一次机会时只要有「心」就改用「心」；"
                      "成功后重新从最低可合品质选材料。合成会消耗三尸，拿不到明确回执会立刻停止。")
        note.setWordWrap(True)
        layout.addWidget(note)

        form = self._form()
        self.kind = QComboBox()
        for text, value in self.KIND_ITEMS:
            self.kind.addItem(text, value)
        self.kind.setObjectName("desire.kind")
        form.addRow("三尸种类", self.kind)

        self.start_quality = QSpinBox()
        self.start_quality.setRange(1, 8)
        self.start_quality.setObjectName("desire.start_quality")
        form.addRow("起始材料品质", self.start_quality)

        self.max_quality = QSpinBox()
        self.max_quality.setRange(1, 8)
        self.max_quality.setObjectName("desire.max_material_quality")
        form.addRow("最高材料品质（含）", self.max_quality)
        layout.addLayout(form)

        self.limit_note = QLabel("4=橙：橙→红 是最后一步，红不再当材料；3=紫：紫→橙 后停止。")
        self.limit_note.setWordWrap(True)
        layout.addWidget(self.limit_note)

        self.limits_box = QGroupBox("各品质连续失败上限")
        limits_layout = QGridLayout(self.limits_box)
        limits_layout.setHorizontalSpacing(12)
        self.limits = {}
        self.limit_labels = {}
        for quality in range(1, 9):
            box = QSpinBox()
            box.setRange(1, 99)
            box.setObjectName(f"desire.fail_limits.{quality}")
            self.limits[quality] = box
            label = QLabel(self._quality_label(quality))
            self.limit_labels[quality] = label
            row, column = divmod(quality - 1, 4)
            limits_layout.addWidget(label, row, column * 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            limits_layout.addWidget(box, row, column * 2 + 1)
        limits_layout.setColumnStretch(8, 1)
        layout.addWidget(self.limits_box)

        bottom = self._form()
        self.max_attempts = QSpinBox()
        self.max_attempts.setRange(1, 5000)
        self.max_attempts.setObjectName("desire.max_attempts")
        bottom.addRow("单批次最多合成次数", self.max_attempts)
        self.success_after_failures = QSpinBox()
        self.success_after_failures.setRange(0, 5000)
        self.success_after_failures.setSpecialValueText("关闭")
        self.success_after_failures.setObjectName("desire.success_after_failures")
        self.success_after_failures.setToolTip("跨等阶累计距上次成功的连续失败；达到阈值后首次成功立即停止并提示。0关闭。")
        bottom.addRow("累计连败达到阈值后，成功即停", self.success_after_failures)
        self.expected_rate = QDoubleSpinBox()
        self.expected_rate.setRange(0.1, 100.0)
        self.expected_rate.setDecimals(1)
        self.expected_rate.setSuffix(" %")
        self.expected_rate.setObjectName("desire.expected_rate")
        bottom.addRow("报告理论成功率（默认官方宣称）", self.expected_rate)
        layout.addLayout(bottom)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("开始逐档合成")
        self.native_button = QPushButton("游戏一键合成")
        self.native_button.setToolTip("打开游戏原生材料预览，在游戏内确认")
        self.native_button.setEnabled(False)
        self.stop_button = QPushButton("停止")
        self.report_button = QPushButton("生成并打开报告")
        self.probe_button = QPushButton("诊断现场")
        self.stop_button.setEnabled(False)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.native_button)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.report_button)
        buttons.addWidget(self.probe_button)
        layout.addLayout(buttons)

        self.status = QLabel("等待游戏与插件就绪")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.stats = QPlainTextEdit()
        self.stats.setReadOnly(True)
        self.stats.setPlaceholderText("就绪后这里显示可合成库存")
        self.stats.setMinimumHeight(160)
        layout.addWidget(self.stats, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        # Mac 上输入框只按建议宽度显示，扣掉样式里的内边距和上下按钮后数字会被裁掉，这里给足宽度。
        self.kind.setMinimumWidth(160)
        for box in (self.start_quality, self.max_quality, self.max_attempts, self.success_after_failures,
                    self.expected_rate):
            box.setFixedWidth(130)
        for box in self.limits.values():
            box.setFixedWidth(90)

        self.kind.currentIndexChanged.connect(lambda _: self._save())
        for widget in (self.start_quality, self.max_quality, self.max_attempts, self.success_after_failures):
            widget.valueChanged.connect(lambda _: self._save())
        self.expected_rate.valueChanged.connect(lambda _: self._save())
        for box in self.limits.values():
            box.valueChanged.connect(lambda _: self._save())
        self.start_button.clicked.connect(self.start_requested.emit)
        self.native_button.clicked.connect(self.native_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.report_button.clicked.connect(self.report_requested.emit)
        self.probe_button.clicked.connect(self.probe_requested.emit)
        store.changed.connect(self.sync)
        self.sync(store.snapshot())

    @staticmethod
    def _form() -> QFormLayout:
        """各平台统一靠左；Mac 默认会把整个表单居中。"""
        form = QFormLayout()
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        return form

    def _quality_label(self, quality: int) -> str:
        return f"{quality} {self._quality_names.get(quality, '?')}"

    def set_quality_names(self, names: dict) -> None:
        """用游戏内的真名替换兜底名；连不上游戏时保持兜底。"""
        for key, value in (names or {}).items():
            try:
                self._quality_names[int(key)] = str(value)
            except (TypeError, ValueError):
                continue
        for quality, label in self.limit_labels.items():
            label.setText(self._quality_label(quality))

    def _save(self):
        try:
            self.store.set_desire({
                "kind": self.kind.currentData() or 1,
                "start_quality": self.start_quality.value(),
                "max_material_quality": self.max_quality.value(),
                "fail_limits": {str(q): box.value() for q, box in self.limits.items()},
                "max_attempts": self.max_attempts.value(),
                "success_after_failures": self.success_after_failures.value(),
                "expected_rate": self.expected_rate.value(),
            })
            self.message.setText("参数已保存")
        except (OSError, ValueError) as exc:
            LOG.exception('插件配置保存失败')
            self.message.setText(f"保存失败：{exc}")
            self.sync(self.store.snapshot())

    def sync(self, state):
        config = state.get("desire") or {}
        index = self.kind.findData(int(config.get("kind") or 1))
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(index if index >= 0 else 0)
        self.kind.blockSignals(False)
        for widget, key, default in ((self.start_quality, "start_quality", 1),
                                     (self.max_quality, "max_material_quality", 4),
                                     (self.max_attempts, "max_attempts", 200)):
            widget.blockSignals(True)
            widget.setValue(int(config.get(key) or default))
            widget.blockSignals(False)
        self.success_after_failures.blockSignals(True)
        self.success_after_failures.setValue(int(config.get("success_after_failures", 20)))
        self.success_after_failures.blockSignals(False)
        self.expected_rate.blockSignals(True)
        self.expected_rate.setValue(float(config.get("expected_rate") or 30.0))
        self.expected_rate.blockSignals(False)
        limits = config.get("fail_limits") or {}
        for quality, box in self.limits.items():
            box.blockSignals(True)
            box.setValue(int(limits.get(str(quality)) or limits.get(quality) or 4))
            box.blockSignals(False)

    def set_ready(self, ready: bool):
        self.start_button.setEnabled(bool(ready))
        self.native_button.setEnabled(bool(ready))
        self.report_button.setEnabled(True)
        # 只在两句就绪提示之间切换，不盖掉批次进度和结果。
        texts = ("等待游戏与插件就绪", "已就绪，可以开始合成")
        if self.status.text() in texts:
            self.status.setText(texts[bool(ready)])

    def set_running(self, running: bool):
        self.start_button.setEnabled(not running)
        self.native_button.setEnabled(not running)
        self.stop_button.setEnabled(bool(running))
        self.probe_button.setEnabled(not running)
        self.kind.setEnabled(not running)

    def show_success_pause(self, failures):
        dialog = QMessageBox(QMessageBox.Information, "三尸合成已暂停",
                             f"距离上次成功连续失败 {failures} 次后，本次合成成功，自动合成已停止。\n可以考虑手工进行高阶三尸合成。", parent=self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setModal(True)
        self._success_pause_dialog = dialog
        dialog.open()

    def set_status(self, text: str):
        self.status.setText(text)

    def set_stats(self, text: str):
        self.stats.setPlainText(text)

    def set_message(self, text: str):
        self.message.setText(text)

    def set_report_path(self, path):
        self._report_path = Path(path) if path else None
        if self._report_path is not None and self._report_path.exists():
            self.message.setText(f"报告：{self._report_path}")
            self.open_report_requested.emit()
        elif self._report_path is not None:
            self.message.setText(f"报告未生成：{self._report_path}")
