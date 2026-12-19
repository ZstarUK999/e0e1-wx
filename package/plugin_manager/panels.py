"""插件GUI配置表单。开关即时保存，其他参数点击保存后生效。"""

from __future__ import annotations

import logging
from pathlib import Path
from datetime import datetime
from decimal import Decimal

LOG = logging.getLogger('plugin_manager.configuration')

from PySide6.QtCore import QSignalBlocker, QTime, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTimeEdit, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QListWidget, QListWidgetItem,
)

from .feature_flags import AUCTION_TASKS, task_enabled
from .desire_report.aggregate import KIND_NAMES
from .store import BLOODMOON_POWER_MAX, PRIORITY_MAX, RATIO_MIN, SECONDS_MAX, PluginConfigStore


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
        labels = {"energy": "体力扫荡", "offline_reward": "每小时挂机收益", "free_summon": "8小时免费召唤", "pet_hatch": "阴契自动解封", "pet_fodder": "狗粮自动合成", "sanshi_tombs": "三尸墓藏收取／重开", "artifact_tombs": "法器墓藏收取／重开", "sanshi_raid": "三尸盗掠", "artifact_raid": "法器盗掠", "sanshi_fill": "三尸填土", "artifact_fill": "法器填土", "arena": "定时斗法", "routine_market": "黄泉集市", "routine_fixed": "固定玩法", "routine_legion": "阴司日常"}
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
        elif task_id == "offline_reward":
            self._number("params.claim_interval_seconds", "领取间隔（秒）", params.get("claim_interval_seconds", 3600))
        elif task_id == 'free_summon':
            note = QLabel('冷却到期后点击正常免费召唤入口；按游戏的8小时冷却安排下次检查。若出现广告，等待正常广告流程完成。')
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == 'pet_hatch':
            from package.daily_tasks.pet_hatch import PET_EGGS
            from package.ui.styles import TOKENS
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
                item.setCheckState(Qt.CheckState.Checked if id in params.get('item_ids', []) else Qt.CheckState.Unchecked)
            self._field('params.item_ids', '自动解封种类（可多选）', choices)
            note = QLabel('按实际品质从高到低解封；同品质按道具排序。先一键领取已完成阴契、点击空白关闭结果，再填满可用解封槽和已解锁的等待队列。不购买槽位或使用黄金加速。阴契不足时每30分钟后台复查；正在解封的按完成时间领取，等待期间不打开页面。')
            note.setWordWrap(True)
            layout.addWidget(note)
        elif task_id == 'pet_fodder':
            note = QLabel('从畜生道开始，依次处理饿鬼道和人道；进阶到地狱道后不再使用。\n'
                          '依次合成进度0+0、1+1、3+3；3+3未进阶时继续投入进度3材料。\n'
                          '自动关闭进阶弹窗。不使用锁定、出战或编队中的鬼仆，不使用献祭道具。')
            note.setWordWrap(True)
            layout.addWidget(note)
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
                              "每天到点自动购买勾选项，再用刷新次数继续找。")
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
                note = QLabel("签到、阴司通宝、砍一刀、鬼门关。每小时检查俸禄，满20人签到后领取。黄泉货舫首次运送后立即退出，不重新挑战。20:00 后人数超过 50 才买砍价商品，23:00 售价为负也买；"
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
        self.test_button = QPushButton("测试执行")
        self.test_button.setObjectName(task_id + ".test")
        self.test_button.setEnabled(False)
        layout.addWidget(self.test_button)
        self.enabled.toggled.connect(self._toggle)
        self.save_button.clicked.connect(self.save)
        store.changed.connect(self.sync_switch)
        set_checked(self.enabled, task["enabled"])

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


class BloodmoonPanel(QWidget):
    """血月战场：战旗探测是只读展示，加速与攻击只走正常按钮并保留游戏全部限制。

    战旗探测由「开始/停止探测」按钮控制，运行状态不写配置；其余功能统一跟随总开关，
    但只有游戏在血月地图里、插件就绪时才真正执行。
    """

    probe_requested = Signal(bool)
    mark_requested = Signal(bool)
    diagnose_requested = Signal()
    reset_requested = Signal()
    rebuild_requested = Signal(object)

    SUB_SWITCHES = (('speed_up', '启用自动赶路'), ('attack', '启用自动挑战'),
                    ('stealth_mark', '启用隐匿标注与状态检查'),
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
        note = QLabel("自动赶路、自动挑战直接调用游戏接口，"
                      "赶路间隔可调，剩余8～10秒最多再尝试一次，低于8秒停止。\n"
                      "显示已同步的隐匿玩家头像和行军路线；自动挑战仍按节点驻留资格选敌。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.enabled = QCheckBox("血月总开关（加速、挑战、隐匿标注、语音辅助）")
        self.enabled.setObjectName("bloodmoon.enabled")
        layout.addWidget(self.enabled)

        self.master_note = QLabel("关闭总开关会暂停全部血月功能，并保留下方设置；开启后分别按加速、挑战与隐匿标注开关运行。\n"
                                 "诊断和复位不受总开关控制。")
        self.master_note.setWordWrap(True)
        layout.addWidget(self.master_note)
        self.sub_switches = {}
        for key, title in self.SUB_SWITCHES:
            box = QCheckBox(title)
            box.setObjectName('bloodmoon.' + key + '.enabled')
            box.toggled.connect(lambda on, key=key: self._patch({key: {'enabled': on}}))
            self.sub_switches[key] = box

        self.record_box = self._build_record_box()
        layout.addWidget(self.record_box)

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
        layout.addWidget(self.probe_box)

        self.speed_box = QGroupBox("自动赶路（UI触发：点游戏「加速行军」）")
        speed_layout = QVBoxLayout(self.speed_box)
        speed_layout.addWidget(self.sub_switches['speed_up'])
        speed_form = QFormLayout()
        self.speed_times = QSpinBox()
        self.speed_times.setRange(0, 99)
        self.speed_times.setSuffix(" 次")
        self.speed_times.setObjectName("bloodmoon.speed_up.max_times")
        speed_form.addRow("单次行军最多加速", self.speed_times)
        self.speed_interval = QDoubleSpinBox()
        self.speed_interval.setDecimals(3)
        self.speed_interval.setSingleStep(0.1)
        self.speed_interval.setRange(0, 3600)
        self.speed_interval.setSuffix(" 秒")
        self.speed_interval.setObjectName("bloodmoon.speed_up.interval_seconds")
        self.speed_interval.setSpecialValueText("跟随游戏间隔")
        self.speed_interval.setToolTip("0：读取游戏 MarchSpeedUpCD；正数：使用自定义秒数，支持三位小数（例如0.25秒）。8～10秒窗口内最多尝试一次，仍遵守请求间隔；低于8秒不发送。")
        speed_form.addRow("赶路请求间隔（0跟随游戏）", self.speed_interval)
        # UI触发只按游戏自己的加速冷却（MarchSpeedUpCD）点击，自定义间隔不再生效。
        speed_form.setRowVisible(self.speed_interval, False)
        speed_hint = QLabel("开始行军、行军刷新时自动打开目的地的建筑面板并点「加速行军」；冷却跟随游戏，"
                            "剩余时间低于游戏下限或道具不足时不点。")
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
        self.attack_limit.setSpecialValueText("不限制")
        self.attack_limit.setObjectName("bloodmoon.attack.power_limit")
        attack_form.addRow("目标战力上限（万）", self.attack_limit)
        self.attack_lowest_first = QCheckBox("从最低战力开始攻击")
        self.attack_lowest_first.setObjectName("bloodmoon.attack.lowest_power_first")
        self.attack_lowest_first.setToolTip("开启：优先攻击符合条件中战力最低的玩家；关闭：优先攻击战力最高的玩家。切换后立即保存，下次选敌生效。")
        attack_form.addRow("攻击顺序", self.attack_lowest_first)
        self.attack_mode = QComboBox()
        self.attack_mode.setObjectName("bloodmoon.attack.mode")
        self.attack_mode.addItem("UI触发", "event")
        self.attack_mode.addItem("提前量循环", "predictive")
        self.attack_mode.setToolTip("UI触发：己方到达建筑、己方战斗结束、本节点玩家变化时，打开本节点的队列详情并点游戏的「攻击」按钮。提前量循环：插件直接发挑战请求。")
        attack_form.addRow("攻击模式", self.attack_mode)
        self.attack_lead = QSpinBox()
        self.attack_lead.setRange(0, 10000)
        self.attack_lead.setSingleStep(100)
        self.attack_lead.setSuffix(" 毫秒")
        self.attack_lead.setSpecialValueText("关闭提前尝试")
        self.attack_lead.setObjectName("bloodmoon.attack.lead_ms")
        self.attack_lead.setToolTip("开启动态提前量且有样本时，使用近10秒攻击接口平均RTT的一半（向上取整至毫秒，最多10000ms）；关闭动态提前量或无样本时使用此配置。0始终关闭提前尝试。自己抵达、战斗结束、目标抵达共用实际提前量。")
        attack_form.addRow("攻击提前量 x", self.attack_lead)
        self.attack_interval = QSpinBox()
        self.attack_interval.setRange(1, 10000)
        self.attack_interval.setSingleStep(10)
        self.attack_interval.setSuffix(" 毫秒")
        self.attack_interval.setObjectName("bloodmoon.attack.interval_ms")
        self.attack_interval.setToolTip("每轮重新选择合法目标并发送挑战的间隔，默认200ms；不等待任何旧包回执。")
        attack_form.addRow("循环间隔 y", self.attack_interval)
        self.attack_dynamic_lead = QCheckBox("启用动态提前量")
        self.attack_dynamic_lead.setObjectName("bloodmoon.attack.dynamic_lead")
        self.attack_dynamic_lead.setToolTip("开启时使用近10秒平均RTT/2；无样本时使用配置值。关闭时始终使用配置值。切换后立即保存，下次扫描生效。")
        dynamic_row = QHBoxLayout()
        dynamic_row.addWidget(self.attack_dynamic_lead)
        self.attack_latency_status = QLabel("RTT/2：暂无回包样本")
        self.attack_latency_status.setWordWrap(True)
        dynamic_row.addWidget(self.attack_latency_status, 1)
        attack_form.addRow(dynamic_row)
        attack_hint = QLabel("只攻击战力低于我方、且低于此上限的玩家；0 表示只按我方战力筛选。提前量循环：每隔 y 毫秒选敌并挑战，允许在提前窗口尝试即将到达的目标，不等待旧包回执。UI触发：己方到达建筑、己方战斗结束、本节点玩家变化时，自动打开本节点的队列详情，从游戏显示「攻击」按钮的玩家里选一个并点击（与手点相同）；不使用提前量和循环间隔。有合法目标才打开界面；被拒绝或接受后3秒未开战的目标，等它状态变化后再试，其他合法目标立即尝试。紧急撤离也改为点击目标己方节点的「行军」按钮：待命时立即点，行军或战斗中等到达或战斗结束再点。")
        attack_hint.setWordWrap(True)
        attack_layout.addWidget(attack_hint)
        attack_layout.addLayout(attack_form)
        self.attack_status = QLabel("未启用")
        self.attack_status.setWordWrap(True)
        attack_layout.addWidget(self.attack_status)
        layout.addWidget(self.attack_box)

        self.mark_box = QGroupBox("隐匿玩家头像与行军路线")
        mark_layout = QVBoxLayout(self.mark_box)
        mark_layout.addWidget(self.sub_switches['stealth_mark'])
        mark_note = QLabel("使用已同步的行军数据，显示隐匿玩家的队列头像、行军动画和路线。"
                           "关闭血月功能后恢复游戏原来的显示规则；尚在行军的目标不会因此变为可挑战目标。")
        mark_note.setWordWrap(True)
        mark_layout.addWidget(mark_note)
        layout.addWidget(self.mark_box)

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
        self.attack_lowest_first.toggled.connect(lambda value: self._patch({"attack": {"lowest_power_first": value}}))
        self.probe_start.clicked.connect(lambda: self.probe_requested.emit(True))
        self.probe_stop.clicked.connect(lambda: self.probe_requested.emit(False))
        self.diagnose_button.clicked.connect(self.diagnose_requested.emit)
        self.reset_button.clicked.connect(self.reset_requested.emit)
        # 参数即改即存：数值框只在回车、方向键或失焦时提交，避免输入中途的半截数字被保存。
        for widget, patch in ((self.probe_refresh, self._probe_patch), (self.probe_top, self._probe_patch),
                              (self.speed_times, self._speed_patch), (self.speed_interval, self._speed_patch),
                              (self.attack_limit, self._attack_patch), (self.attack_lead, self._attack_patch),
                              (self.attack_interval, self._attack_patch)):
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

    def _speed_patch(self) -> dict:
        return {"speed_up": {"max_times": self.speed_times.value(),
                             "interval_seconds": self.speed_interval.value()}}

    def _attack_patch(self) -> dict:
        return {"attack": {"power_ratio": 100, "power_limit": min(BLOODMOON_POWER_MAX, int(Decimal(str(self.attack_limit.value())) * 10000)),
                           "max_battles": 0, "wait_seconds": 0,
                           "lowest_power_first": self.attack_lowest_first.isChecked(),
                           "mode": self.attack_mode.currentData(),
                           "dynamic_lead": self.attack_dynamic_lead.isChecked(),
                           "interval_ms": self.attack_interval.value(),
                           "lead_ms": self.attack_lead.value()}}

    def sync(self, state):
        bloodmoon = state.get("bloodmoon") or {}
        self._status_config = bloodmoon
        set_checked(self.record_enabled, bool((bloodmoon.get('recording') or {}).get('enabled')))
        for key, box in self.sub_switches.items():
            set_checked(box, bool((bloodmoon.get(key) or {}).get('enabled')))
        probe = bloodmoon.get("flag_probe") or {}
        speed = bloodmoon.get("speed_up") or {}
        attack = bloodmoon.get("attack") or {}
        blocker = QSignalBlocker(self.attack_mode)
        self.attack_mode.setCurrentIndex(max(0, self.attack_mode.findData(attack.get("mode", "event"))))
        del blocker
        event_mode = self.attack_mode.currentData() == "event"
        for widget in (self.attack_lead, self.attack_dynamic_lead, self.attack_interval):
            widget.setEnabled(not event_mode)
        set_checked(self.attack_dynamic_lead, bool(attack.get("dynamic_lead", False)))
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
                              (self.speed_times, speed.get("max_times", 15)),
                              (self.attack_lead, attack.get("lead_ms", 200)),
                              (self.attack_interval, attack.get("interval_ms", 200))):
            if widget.value() != value:
                blocker = QSignalBlocker(widget)
                widget.setValue(int(value))
                del blocker
        self.set_ready(getattr(self, '_ready', False))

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
        names = {'speed_up': '赶路', 'attack': '挑战', 'stealth_mark': '隐匿标注', 'voice_assist': '语音'}
        running = [names[key] for key, _title in self.SUB_SWITCHES
                   if key != 'voice_assist' and (bloodmoon.get(key) or {}).get('enabled')]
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

    def set_attack_status(self, text: str) -> None:
        self.attack_status.setText(text)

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
        layout = QVBoxLayout(self)
        heading = QLabel("三尸自动合成")
        heading.setObjectName("panelTitle")
        layout.addWidget(heading)
        note = QLabel("从最低的、凑得出一对的品质档开始两两合成，某品质连续失败到上限就把材料品质升一档；"
                      "同一档里先用「凡」当材料，本档最后一次机会时只要有「心」就改用「心」；"
                      "成功后重新从最低可合品质选材料。合成会消耗三尸，拿不到明确回执会立刻停止。")
        note.setWordWrap(True)
        layout.addWidget(note)

        form = QFormLayout()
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
        limits_layout = QFormLayout(self.limits_box)
        self.limits = {}
        for quality in range(1, 9):
            box = QSpinBox()
            box.setRange(1, 99)
            box.setObjectName(f"desire.fail_limits.{quality}")
            self.limits[quality] = box
            limits_layout.addRow(self._quality_label(quality), box)
        layout.addWidget(self.limits_box)

        bottom = QFormLayout()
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
        layout.addWidget(self.stats, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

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

    def _quality_label(self, quality: int) -> str:
        return f"{quality} {self._quality_names.get(quality, '?')}"

    def set_quality_names(self, names: dict) -> None:
        """用游戏内的真名替换兜底名；连不上游戏时保持兜底。"""
        for key, value in (names or {}).items():
            try:
                self._quality_names[int(key)] = str(value)
            except (TypeError, ValueError):
                continue
        for quality, box in self.limits.items():
            label = self.limits_box.layout().labelForField(box)
            if label is not None:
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
