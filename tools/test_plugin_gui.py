"""独立插件GUI测试；不运行微信、不连接CDP。"""
import copy
import importlib
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTime
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QCheckBox, QSpinBox


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def modules():
    try:
        return importlib.import_module("package.plugin_manager.store"), importlib.import_module("package.plugin_manager.window")
    except ModuleNotFoundError as exc:
        if exc.name.startswith("package.plugin_manager"):
            pytest.fail("独立插件GUI尚未实现")
        raise


def test_scanned_player_double_click_switches_page_and_emits_target(window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTreeWidgetItem
    scan=window.pages['legion'].scan
    spy=QSignalSpy(window.player_requested)
    row=QTreeWidgetItem(scan.tree,['扫描玩家','12300123'])
    row.setData(0,Qt.ItemDataRole.UserRole,('player',12300123))
    scan.tree.itemDoubleClicked.emit(row,0)
    assert window.stack.currentWidget() is window.pages['player']
    assert spy.count()==1 and spy.at(0)==['12300123']
    assert '12300123' in window.pages['player'].subject.text()
    window.pages['player'].current_player_button.click()
    assert spy.at(1)==['']


@pytest.fixture
def window(app, tmp_path):
    s, w = modules()
    instance = w.PluginWindow(s.PluginConfigStore(tmp_path / "plugins.json"))
    yield instance
    instance.close()
    instance.deleteLater()
    app.processEvents()


def test_store_defaults_independent_and_only_configuration(app, tmp_path):
    s, _ = modules()
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    state = store.snapshot()
    assert set(state) == {"version", "daily", "player", "ui", "treasure", "damage", "desire", "bloodmoon", "battle_assist", "voice", "auction"}
    assert state["ui"]["delay_ms"] == 500
    assert state["treasure"] == {"enabled": False, "auto_dump": False, "overlay": False, "refresh_seconds": 30}
    assert state["damage"] == {"enabled": False, "auto_csv": True}
    assert not state["daily"]["enabled"]
    assert len(state["daily"]["tasks"]) == 19
    assert not any(t["enabled"] for t in state["daily"]["tasks"].values())
    assert not state["player"]["enabled"]
    assert not store.path.exists()
    store.set_task_enabled("energy", True)
    assert s.PluginConfigStore(store.path).snapshot() == store.snapshot()
    assert not store.snapshot()["daily"]["enabled"]


def test_new_gui_defaults_do_not_depend_on_editable_cli_configuration(app, tmp_path, monkeypatch):
    s, _ = modules()
    import package.daily_tasks.config as legacy
    missing = tmp_path / "missing-cli.json"
    monkeypatch.setattr(legacy, "DEFAULT_CONFIG_PATH", missing)
    if hasattr(s, "load_config"):
        def invalid_legacy(*args):
            raise ValueError("旧CLI配置损坏")
        monkeypatch.setattr(s, "load_config", invalid_legacy)
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    assert len(store.snapshot()["daily"]["tasks"]) == 19
    assert store.snapshot()["daily"]["tasks"]["energy"]["params"]["trigger_ratio"] == 0.9
    assert not store.snapshot()["daily"]["enabled"]


def test_store_validation_precedes_save_and_emits_copies(app, tmp_path):
    s, _ = modules()
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    changes = []
    store.changed.connect(changes.append)
    store.set_daily_enabled(True)
    changes[-1]["daily"]["enabled"] = False
    assert store.snapshot()["daily"]["enabled"]
    before = store.path.read_bytes()
    with pytest.raises(ValueError):
        store.update_task("energy", {"params": {"trigger_ratio": 1.2}})
    with pytest.raises(ValueError):
        store.set_task_enabled("missing", True)
    assert before == store.path.read_bytes()
    assert len(changes) == 1


def test_invalid_saved_config_is_not_overwritten(app, tmp_path):
    s, _ = modules()
    path = tmp_path / "plugins.json"
    path.write_text('{"version":1,"runtime_state":{}}', encoding="utf-8")
    with pytest.raises(ValueError):
        s.PluginConfigStore(path)
    assert "runtime_state" in path.read_text(encoding="utf-8")
    path.write_text('{"version":1,"version":2}', encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        s.PluginConfigStore(path)


def test_tree_navigation_and_truthful_unconnected_state(window):
    tree = window.tree
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == ["全局设置", "日常自动化", "PVE辅助", "血月战场", "玩家信息透视", "拍卖助手", "PVP伤害分析", "摸金地图", "三尸合成", "调试信息"]
    children = lambda key: [window.items[key].child(i).text(0) for i in range(window.items[key].childCount())]
    assert children("bloodmoon") == ["血月数据透视", "血月积极度考核", "战旗升级"]
    assert 'voice' not in window.items
    assert children("player") == ["阴司透视"]
    assert children("auction") == ["酆都拍卖"]
    root = tree.topLevelItem(1)
    assert [root.child(i).text(0) for i in range(root.childCount())] == ["日常扫荡", "鬼仆", "阴墟墓葬", "黄泉集市", "固定玩法", "阴司日常", "首领对战", "堵门玩法", "定时斗法", "定时拍卖准备"]
    assert children("damage") == ["斗法模拟器"]
    assert not window.pages["friend_sim"].simulate.isEnabled()
    assert set(window.pages) == {"global", "daily", "energy", "pet_hatch", "mines", "arena", "daily_auctions", "routine_market", "routine_fixed", "routine_legion", "boss_daily", "pve_daily", "battle_assist", "talisman", "control_chain", "zhongkui", "bloodmoon", "voice", "season_insight", "season_activity", "flag_upgrade", "player", "treasure", "legion", "auction", "fengdu_auction", "damage", "friend_sim", "desire", "debug"}
    assert "未接入" in window.connection_label.text()
    assert not window.game_connected
    # 血月页已接入：有开关，但游戏与插件未就绪时按钮一律不可用。
    bloodmoon = window.pages["bloodmoon"]
    assert bloodmoon.findChildren(QCheckBox)
    assert not bloodmoon.probe_start.isEnabled()
    assert not bloodmoon.diagnose_button.isEnabled()
    assert not hasattr(window, "bridge")
    tree.setCurrentItem(window.items['season_activity'])
    assert window.stack.currentWidget() is window.pages['season_activity']
    assert not window.pages['season_activity'].refresh.isEnabled()
    tree.setCurrentItem(window.items['mines'])
    assert window.stack.currentWidget() is window.pages["mines"]


def test_root_only_switches_and_child_switch_sync(window):
    root = window.pages["daily"]
    assert len(root.findChildren(QCheckBox)) == 21
    assert not root.findChildren(QSpinBox)
    root.toggles["energy"].setChecked(True)
    child = window.task_panels["energy"]
    assert child.enabled.isChecked()
    assert window.store.snapshot()["daily"]["tasks"]["energy"]["enabled"]
    child.enabled.setChecked(False)
    assert not root.toggles["energy"].isChecked()
    # 总开关改语义：全选／反选全部任务，不再直接代表“自动运行”。
    assert root.run_button.text() == "开始日常自动化"
    root.master.setChecked(True)
    assert all(task["enabled"] for task in window.store.snapshot()["daily"]["tasks"].values())
    assert window.store.snapshot()["daily"]["enabled"]
    root.master.setChecked(False)
    assert not any(task["enabled"] for task in window.store.snapshot()["daily"]["tasks"].values())
    root.toggles["energy"].setChecked(True)
    assert not root.master.isChecked()


def test_automation_button_requests_start_and_stop(window):
    from PySide6.QtTest import QSignalSpy
    spy = QSignalSpy(window.automation_requested)
    daily = window.pages["daily"]
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    assert daily.run_button.isEnabled()
    daily.set_automation_running(True)
    assert daily.run_button.text() == "停止日常自动化"
    daily.run_button.click()
    assert spy.at(0) == [False]
    daily.set_automation_running(False)
    daily.run_button.click()
    assert spy.at(1) == [True]


def test_global_settings_edits_ui_delay(window):
    global_panel = window.pages["global"]
    assert global_panel.delay.value() == 500
    global_panel.delay.setValue(800)
    global_panel.save_button.click()
    assert window.store.snapshot()["ui"]["delay_ms"] == 800
    assert "已保存" in global_panel.message.text()


def test_hidden_activity_defers_rebuild_until_visible(window, app):
    panel = window.pages['season_activity']
    panel.show_bucket({'activity_members':['1'], 'activity_wars':{
        'w': {'warId':'w', 'rows':[{'id':1, 'name':'A'}]}}})
    assert panel.summary.rowCount() == 0
    window.show_main_ui()
    window.stack.setCurrentWidget(panel)
    window.show()
    app.processEvents()
    assert panel.summary.rowCount() == 1
    assert panel.summary.item(0,1).text() == 'A'


def test_retired_scan_stays_hidden_and_legacy_setting_persists(window):
    from package.plugin_manager.store import PluginConfigStore,default_config,validate_config
    box=window.pages['global'].legion_scan_auto_start
    assert not box.isChecked()
    legacy=default_config();legacy['ui'].pop('legion_scan_auto_start')
    assert validate_config(legacy)['ui']['legion_scan_auto_start'] is False
    assert box.isHidden() and not box.isEnabled()
    scan = window.pages['legion'].scan
    assert scan.isHidden() and not scan.relative_timer.isActive()
    assert scan.tree.topLevelItemCount() == 0
    window.store.set_legion_scan_auto_start(True)
    assert window.store.snapshot()['ui']['legion_scan_auto_start'] is True
    assert PluginConfigStore(window.store.path).snapshot()['ui']['legion_scan_auto_start'] is True
    window.store.set_legion_scan_auto_start(False)
    assert not box.isChecked()
    invalid=default_config();invalid['ui']['legion_scan_auto_start']=1
    with pytest.raises(ValueError):validate_config(invalid)


def test_ui_delay_rejects_out_of_range_and_non_integers(app, tmp_path):
    s, _ = modules()
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    store.set_ui_delay(0)
    assert store.snapshot()["ui"]["delay_ms"] == 0
    for bad in (-1, 5001, 1.5, True, "500"):
        raw = store.snapshot()
        raw["ui"]["delay_ms"] = bad
        try:
            s.validate_config(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"非法延时未被拒绝：{bad}")
    assert store.snapshot()["ui"]["delay_ms"] == 0


def test_pending_parameter_edits_survive_live_switch_save(window):
    panel = window.task_panels["energy"]
    spy = QSignalSpy(window.configuration_changed)
    panel.fields["params.trigger_ratio"].setValue(85)
    panel.fields["schedule.interval_seconds"].setValue(45)
    assert spy.count() == 0
    assert window.store.snapshot()["daily"]["tasks"]["energy"]["params"]["trigger_ratio"] == 0.9
    panel.enabled.setChecked(True)
    assert spy.count() == 1
    assert panel.fields["params.trigger_ratio"].value() == 85
    panel.save_button.click()
    saved = window.store.snapshot()["daily"]["tasks"]["energy"]
    assert saved["params"]["trigger_ratio"] == 0.85
    assert saved["schedule"]["interval_seconds"] == 45
    assert saved["params"]["restore_original"]
    assert spy.count() == 2
    reward = window.task_panels["offline_reward"]
    reward.fields["params.claim_interval_seconds"].setValue(7200)
    reward.save_button.click()
    assert window.store.snapshot()["daily"]["tasks"]["offline_reward"]["params"]["claim_interval_seconds"] == 7200


def test_mine_groups_and_arena_validation(window):
    raid = window.task_panels["sanshi_raid"]
    raid.fields["params.minimum_tombs"].setValue(18)
    raid.save_button.click()
    saved = window.store.snapshot()["daily"]["tasks"]
    assert saved["sanshi_raid"]["params"]["minimum_tombs"] == 18
    # 改三尸不影响法器，法器默认是自己的门槛10。
    assert saved["artifact_raid"]["params"]["minimum_tombs"] == 10
    assert "params.minimum_tombs" not in window.task_panels["sanshi_fill"].fields
    assert "params.recruit" in window.task_panels["sanshi_tombs"].fields
    arena = window.task_panels["arena"]
    # 斗法改成勾选名单：名单来自游戏排行，勾选的 ID 才保存。
    arena.set_exclude_rows([{"id": 456, "name": "甲", "legion": "A"}, {"id": 789, "name": "乙", "legion": "B"}])
    arena.exclude_rows[456].setCheckState(0, Qt.CheckState.Checked)
    arena.save_button.click()
    assert window.store.snapshot()["daily"]["tasks"]["arena"]["params"]["excluded_player_ids"] == [456]
    arena.set_cross_rows([{"id": 999, "name": "丙", "legion": "C"}])
    arena.cross_rows[999].setCheckState(0, Qt.CheckState.Checked)
    arena.fields["params.skip_same_legion"].setChecked(True)
    arena.save_button.click()
    cross_params = window.store.snapshot()["daily"]["tasks"]["arena"]["params"]
    assert cross_params["cross_arena_excluded_ids"] == [999]
    assert cross_params["skip_same_legion"] is True
    # 固定不挑战的玩家不出现在任何一个名单里；已保存但这次没拉到的 ID 保留勾选。
    arena.set_exclude_rows([{"id": 12402987, "name": "隐藏"}, {"id": 789, "name": "乙"}])
    assert 12402987 not in arena.exclude_rows and arena.exclude_tree.topLevelItemCount() == 2
    assert arena.exclude_rows[456].checkState(0) == Qt.CheckState.Checked
    arena.set_cross_rows([{"id": 12402987, "name": "隐藏"}])
    assert 12402987 not in arena.cross_rows and list(arena.cross_rows) == [999]
    # 两个「拉取」按钮都要经窗口转发出去，运行时才能接到。
    spy = QSignalSpy(window.exclude_requested)
    arena.exclude_pull.click()
    arena.cross_pull.click()
    assert spy.count() == 2
    assert [spy.at(i) for i in range(2)] == [["arena", "arena"], ["arena", "cross"]]
    before = window.store.path.read_bytes()
    arena.fields["schedule.start"].setTime(QTime(23, 0))
    arena.save_button.click()
    assert before == window.store.path.read_bytes()
    assert "失败" in arena.message.text()


def test_manual_test_requires_real_connection_confirmation_and_not_busy(window):
    spy = QSignalSpy(window.test_requested)
    assert window.test_actions_for("energy")["energy"].text() == "测试执行"
    assert not window.test_actions_for("energy")["energy"].isEnabled()
    assert set(window.test_actions_for("mines")) == {"sanshi_tombs", "artifact_tombs", "sanshi_raid", "artifact_raid", "sanshi_fill", "artifact_fill"}
    window.request_test("energy", confirmed=True)
    assert spy.count() == 0
    window.set_connection(connected=True, target_appid="wrong", runtime_ready=True)
    assert not window.game_connected
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=False)
    assert not window.test_actions_for("energy")["energy"].isEnabled()
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    window.request_test("energy", confirmed=False)
    assert spy.count() == 0
    window.request_test("energy", confirmed=True)
    assert spy.count() == 1
    assert spy.at(0) == ["energy", {"force_trigger": True}]
    assert not window.test_actions_for("energy")["energy"].isEnabled()
    window.finish_test("energy", "测试回执：完成")
    assert window.test_actions_for("energy")["energy"].isEnabled()
    assert "完成" in window.action_label.text()


def test_debug_link_not_opened_until_click(window):
    calls = []
    window.chrome_opener = lambda link: calls.append(link) or True
    debug = window.pages["debug"]
    assert not debug.open_button.isEnabled()
    link = "devtools://devtools/bundled/inspector.html?ws=127.0.0.1:62000"
    window.set_debug_link(link)
    assert debug.link.text() == link
    assert not calls
    debug.open_button.click()
    assert calls == [link]
    for invalid in ("https://untrusted.example/", "file:///c:/secret", "devtools://devtools/bundled/inspector.html?ws=evil.example:62000"):
        window.set_debug_link(invalid)
        assert not debug.open_button.isEnabled()
    assert calls == [link]


def test_reset_current_session_not_configuration(window):
    window.store.set_task_enabled("energy", True)
    window.set_player_information("当前玩家公开信息", "玩家A")
    window.set_debug_link("devtools://devtools/bundled/inspector.html?ws=127.0.0.1:62000")
    saved = window.store.path.read_bytes()
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    window.reset_session()
    assert not window.game_connected
    assert window.pages["player"].text.toPlainText() == ""
    assert window.pages["debug"].link.text() == ""
    assert saved == window.store.path.read_bytes()
    assert window.store.snapshot()["daily"]["tasks"]["energy"]["enabled"]


def test_single_instance_lock_blocks_second_until_released(app, tmp_path):
    guard = importlib.import_module("package.runtime.instance_guard")
    first = guard.InstanceGuard(tmp_path / "plugin.lock")
    second = guard.InstanceGuard(tmp_path / "plugin.lock")
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_single_instance_is_exclusive_across_processes(app, tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    from package.runtime.instance_guard import InstanceGuard
    lock_path = tmp_path / "plugin.lock"
    guard = InstanceGuard(lock_path)
    assert guard.acquire()
    code = "import sys; from pathlib import Path; from package.runtime.instance_guard import InstanceGuard; guard=InstanceGuard(Path(sys.argv[1])); acquired=guard.acquire(); print(int(acquired)); guard.release()"
    try:
        process = subprocess.run([sys.executable, "-c", code, str(lock_path)], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15)
        assert process.returncode == 0, process.stderr
        assert process.stdout.strip() == "0"
    finally:
        guard.release()


def test_close_emits_shutdown_without_saving_session(window):
    spy = QSignalSpy(window.shutdown_requested)
    window.set_player_information("临时展示", "自己")
    window.close()
    assert spy.count() == 1
    assert not window.store.path.exists()


@pytest.mark.parametrize("change", ["disconnect", "runtime", "busy", "close"])
def test_confirmation_rechecks_runtime_state_before_dispatch(window, monkeypatch, change):
    from PySide6.QtWidgets import QMessageBox
    spy = QSignalSpy(window.test_requested)
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    def answer(*args):
        if change == "disconnect":
            window.set_connection(connected=False)
        elif change == "runtime":
            window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=False)
        elif change == "busy":
            window._busy_task = "arena"
        else:
            window._closing = True
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", answer)
    window.request_test("energy")
    assert spy.count() == 0
    window._busy_task = None


def test_store_rejects_wrong_schedule_kinds_before_window_creation(app, tmp_path):
    s, _ = modules()
    for task_id in ("arena", "energy"):
        raw = s.default_config()
        task = raw["daily"]["tasks"][task_id]
        task["schedule"] = {"kind": "interval", "interval_seconds": 1} if task_id == "arena" else {"kind": "daily_window", "start": "10:28", "end": "10:30", "interval_seconds": 1}
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        before = path.read_bytes()
        with pytest.raises(ValueError):
            s.PluginConfigStore(path)
        assert path.read_bytes() == before


def test_store_rejects_values_that_gui_would_silently_clamp(app, tmp_path):
    s, _ = modules()
    patches = [
        {"params": {"trigger_ratio": 0.001}}, {"params": {"trigger_ratio": 0.85555}},
        {"schedule": {"interval_seconds": 700000}}, {"schedule": {"interval_seconds": 60.0001}}, {"priority": 1000001},
    ]
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    for patch in patches:
        with pytest.raises(ValueError):
            store.update_task("energy", patch)
    assert not store.path.exists()


def test_supported_numeric_boundaries_roundtrip_without_parameter_changes(app, tmp_path):
    s, w = modules()
    store = s.PluginConfigStore(tmp_path / "plugins.json")
    store.update_task("energy", {"params": {"trigger_ratio": 0.01}, "priority": 1000000, "schedule": {"interval_seconds": 604800}})
    before = store.snapshot()
    window = w.PluginWindow(store)
    try:
        window.task_panels["energy"].save_button.click()
        assert store.snapshot() == before
    finally:
        window.close()


def test_busy_close_waits_for_completion_and_emits_once(window):
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    window.request_test("energy", confirmed=True)
    spy = QSignalSpy(window.shutdown_requested)
    assert not window.close()
    assert spy.count() == 1
    assert window._busy_task == "energy"
    window.finish_test("energy", "已完成收尾")
    assert window._busy_task is None
    assert not window.game_connected
    assert spy.count() == 1


def test_save_failure_reverts_live_checkbox_without_discarding_draft(window, monkeypatch):
    s, _ = modules()
    panel = window.task_panels["energy"]
    panel.fields["params.trigger_ratio"].setValue(85)
    def fail(*args):
        raise OSError("磁盘无法写入")
    monkeypatch.setattr(s.os, "replace", fail)
    panel.enabled.setChecked(True)
    assert not panel.enabled.isChecked()
    assert not window.pages["daily"].toggles["energy"].isChecked()
    assert panel.fields["params.trigger_ratio"].value() == 85
    assert not window.store.path.exists()
    assert "保存失败" in panel.message.text()


def test_real_qasync_entry_opens_and_closes_offscreen_without_backend(app, tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    code = '''
import json, sys
from pathlib import Path
from PySide6.QtCore import QTimer
import package.plugin_manager.store as store
import package.plugin_manager.window as ui
import package.plugin_manager.runtime as runtime
import plugin_main
from tools.test_plugin_runtime import FakeService, FakeTransport
OriginalRuntime=runtime.PluginRuntime
class FakeRuntime(OriginalRuntime):
    def __init__(self, window):
        super().__init__(window, service=FakeService(), transport=FakeTransport(), process_ready=lambda:False)
runtime.PluginRuntime=FakeRuntime
path = Path(sys.argv[1])
Original = ui.PluginWindow
class AutoCloseWindow(Original):
    def __init__(self, config):
        super().__init__(config)
        QTimer.singleShot(0, self.close)
ui.PluginWindow = AutoCloseWindow
result = plugin_main.main(path)
import logging
assert logging.getLogger('plugin_manager').isEnabledFor(logging.INFO), '每小时INFO日志未启用'
print(json.dumps({"exit":result,"config_written":path.exists(),"lock_left":path.with_name("plugin-manager.lock").exists()}))
'''
    process = subprocess.run([sys.executable, "-c", code, str(tmp_path / "plugins.json")], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == {"exit": 0, "config_written": False, "lock_left": False}


def test_entry_ctrl_c_uses_window_close_instead_of_forced_app_quit(app, tmp_path):
    import subprocess, sys
    from pathlib import Path
    code = '''
import sys, signal, json
from pathlib import Path
from PySide6.QtCore import QTimer
import package.plugin_manager.store as store
import package.plugin_manager.window as ui
import package.plugin_manager.runtime as runtime
import plugin_main
closed=[]
Original=ui.PluginWindow
class Window(Original):
    def __init__(self, config):
        super().__init__(config)
        QTimer.singleShot(0, lambda:signal.raise_signal(signal.SIGINT))
    def closeEvent(self,event):
        closed.append(True)
        super().closeEvent(event)
class FakeRuntime:
    def __init__(self,window):pass
    def start(self):pass
ui.PluginWindow=Window
runtime.PluginRuntime=FakeRuntime
result=plugin_main.main(Path(sys.argv[1]))
print(json.dumps({"exit":result,"closed":len(closed)}))
'''
    root=Path(__file__).resolve().parents[1]
    result=subprocess.run([sys.executable,'-c',code,str(tmp_path/'plugins.json')],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=15)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)=={'exit':0,'closed':1}


def test_expanding_advanced_settings_keeps_neighbour_stable(window, app):
    window.show_main_ui()
    window.stack.setCurrentWidget(window.pages["mines"])
    window.show()
    app.processEvents()
    peer = window.task_panels["sanshi_raid"]
    card = window.task_panels["artifact_raid"]
    before = peer.height()
    card.advanced_toggle.click()
    app.processEvents()
    assert card.advanced.isVisible()
    assert peer.height() == before
    card.advanced_toggle.click()
    app.processEvents()
    assert card.advanced.isHidden()
    assert peer.height() == before


def test_task_buttons_replace_context_menus_and_advanced_fields_start_collapsed(window, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    spy = QSignalSpy(window.test_requested)
    for task_id, panel in window.task_panels.items():
        if task_id == 'boss_daily':
            assert panel.test_button.text() == '测试首领对战（本地演练）'
        elif task_id in {'arena','sanshi_raid','artifact_raid','routine_legion','routine_fixed'}:
            assert panel.test_button.text() == '测试流程（本地样例）'
        else:
            assert panel.test_button.text() == '测试执行'
        assert not panel.test_button.isEnabled()
        assert panel.advanced.isHidden()
        assert not panel.advanced_toggle.isChecked()
        assert panel.advanced_toggle.arrowType() == Qt.ArrowType.RightArrow
        assert '#888' in panel.advanced_toggle.styleSheet()
        for name in ('schedule.interval_seconds', 'timeout_seconds', 'retry_seconds', 'priority'):
            assert panel.advanced.isAncestorOf(panel.fields[name])
        assert panel.contextMenuPolicy() != Qt.ContextMenuPolicy.CustomContextMenu
    assert window.tree.contextMenuPolicy() != Qt.ContextMenuPolicy.CustomContextMenu
    energy = window.task_panels['energy']
    assert not energy.advanced.isAncestorOf(energy.fields['params.trigger_ratio'])
    energy.advanced_toggle.click()
    assert not energy.advanced.isHidden()
    energy.advanced_toggle.click()
    assert energy.advanced.isHidden()
    window.attach_runtime({'energy'})
    window.set_connection(connected=True, target_appid=window.TARGET_APPID, runtime_ready=True)
    assert energy.test_button.isEnabled()
    assert not window.task_panels['arena'].test_button.isEnabled()
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    energy.test_button.click()
    assert spy.count() == 1
    assert not energy.test_button.isEnabled()
    window.finish_test('energy', '完成')
    assert energy.test_button.isEnabled()


def test_main_ui_stays_hidden_until_gate_releases(window, monkeypatch):
    from package.plugin_manager.build_info import BuildInfo
    monkeypatch.setattr("package.plugin_manager.window.build_info", lambda: BuildInfo("release", "1"))
    """启动只显示门禁占位面板；主 UI 必须显式放行后才切过去。"""
    assert window.main_ui_shown is False
    root = window.centralWidget()
    assert root.currentWidget() is window.gate
    window.show_main_ui()
    assert window.main_ui_shown is True
    assert root.currentWidget() is not window.gate
    # 放行之后再退回门禁，主 UI 要收回去（游戏会话断开就是这条路径）。
    window.set_gate('wait_game', '游戏会话已变化')
    assert window.main_ui_shown is False
    assert root.currentWidget() is window.gate


def test_gate_phase_text_and_spinner(window):
    import package.plugin_manager.gate as gate_module

    panel = window.gate
    window.set_gate(gate_module.PHASE_INIT, '正在建立调试链路')
    assert panel.title.text() == '初始化中'
    assert panel.detail.text() == '正在建立调试链路'
    assert not panel.spinner.isHidden()          # 只有"初始化中"才转圈
    window.set_gate(gate_module.PHASE_WAIT_GAME)
    assert panel.title.text() == '请打开游戏'
    assert panel.detail.text() == ''
    assert panel.spinner.isHidden()
    window.set_gate(gate_module.PHASE_MOUNTING, '大厅已确认，正在挂载插件脚本')
    assert panel.title.text() == '游戏已打开，正在挂载脚本'
    assert panel.spinner.isHidden()
    window.set_gate(gate_module.PHASE_DENIED, '账号不在白名单内\n当前登录账号ID：2')
    assert panel.title.text() == '此账号未授权'
    assert panel.spinner.isHidden()


def test_whitelist_reads_project_config_and_frozen_build_ignores_files(monkeypatch):
    """源码读 tools/config/players.json；打包后只认编进 exe 的名单，外部文件不能覆盖。"""
    import sys
    import types
    from package.plugin_manager import whitelist

    ids = whitelist.load_file()
    assert '12402987' in ids and len(ids) >= 17
    assert whitelist.is_allowed('12402987')
    assert not whitelist.is_allowed('99999999') and not whitelist.is_allowed('')
    assert whitelist.parse({'players': ['1', {'id': ' 2 '}, {'id': ''}]}) == {'1', '2'}

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setitem(sys.modules, 'package.plugin_manager.whitelist_data', types.SimpleNamespace(PLAYER_IDS=frozenset({'42'})))
    assert whitelist.allowed_ids() == {'42'}
    monkeypatch.setitem(sys.modules, 'package.plugin_manager.whitelist_data', None)   # 产物里没有名单
    assert whitelist.allowed_ids() == frozenset()


def test_launch_entry_does_not_import_old_main_window(app):
    modules()
    import inspect

    import package.plugin_manager.app as application
    entry = importlib.import_module("plugin_main")
    assert callable(entry.main)
    # 入口是薄壳：装配在 plugin_manager.app 里，且不拉起旧主窗口。
    assert "package.plugin_manager.app" in inspect.getsource(entry)
    assert "MainWindow" not in inspect.getsource(entry)
    assembly = inspect.getsource(application.PluginApplication._create_window)
    assert "window_module.PluginWindow" in assembly
    assert "MainWindow" not in assembly


@pytest.mark.parametrize("platform", ["wechat", "douyin", "androws"])
def test_debug_platform_selection_keeps_main_ui_visible(window, monkeypatch, platform):
    from package.plugin_manager.build_info import BuildInfo
    from package.plugin_manager.app import PluginApplication
    import package.plugin_manager.app as app_module
    monkeypatch.setattr(app_module.window_module, "PluginWindow", lambda store: window)
    monkeypatch.setattr(app_module, "PluginConfigStore", lambda path: window.store)
    debug_info = lambda: BuildInfo("debug", "dev")
    monkeypatch.setattr(app_module, "build_info", debug_info)
    monkeypatch.setattr("package.plugin_manager.window.build_info", debug_info)
    # 在构造实际运行服务之前检查 UI，避免测试连接宿主进程。
    class StopRuntime(Exception):
        pass
    def selected_title(title):
        assert window.main_ui_shown
        raise StopRuntime()
    monkeypatch.setattr(window, "setWindowTitle", selected_title)
    application = PluginApplication(window.store.path, platform=None)
    callbacks = []
    monkeypatch.setattr(window, "select_platform", callbacks.append)
    application._create_window()
    assert not window.main_ui_shown
    with pytest.raises(StopRuntime):
        callbacks[0](platform)
    for phase in ("init", "wait_game", "mounting"):
        window.set_gate(phase, "等待连接")
        assert window.main_ui_shown
        assert window.centralWidget().currentWidget() is window._splitter
    assert not window.game_connected
    assert not window.runtime_ready



def test_delayed_shutdown_shows_single_dialog_with_live_countdown(window, app, monkeypatch):
    from PySide6.QtTest import QTest
    from types import SimpleNamespace
    import package.plugin_manager.window as window_module
    # Qt's real show timer may run late on a busy machine; countdown assertions
    # should measure the configured duration, not test-machine scheduling lag.
    monkeypatch.setattr(window_module, 'time', SimpleNamespace(monotonic=lambda:1000.0))
    window.attach_runtime([])
    window.set_shutdown_estimate(10)
    spy=QSignalSpy(window.shutdown_requested)
    assert not window.close()
    assert window._shutdown_dialog is None
    QTest.qWait(250)
    app.processEvents()
    dialog=window._shutdown_dialog
    assert dialog is not None and dialog.isVisible()
    assert "预计 10 秒后退出" in dialog.countdown.text()
    window._shutdown_started -= 4
    window._update_shutdown_progress()
    assert "预计 6 秒后退出" in dialog.countdown.text()
    assert not window.close()
    assert window._shutdown_dialog is dialog and spy.count()==1
    dialog.reject()
    assert dialog.isVisible()
    window._shutdown_started -= 10
    window._update_shutdown_progress()
    assert "仍在等待当前操作确认" in dialog.countdown.text()
    assert not window._shutdown_complete
    window.complete_shutdown()
    assert not dialog.isVisible()
    assert not window._shutdown_progress_timer.isActive()


def test_fast_shutdown_never_flashes_wait_dialog(window, app):
    from PySide6.QtTest import QTest
    window.attach_runtime([])
    assert not window.close()
    window.complete_shutdown()
    QTest.qWait(250)
    app.processEvents()
    assert window._shutdown_dialog is None
    assert not window._shutdown_delay_timer.isActive()


def test_game_overlay_switch_persists_without_disabling_task_logic(window):
    box=window.pages['global'].game_overlays
    daily=window.store.snapshot()['daily']
    assist=window.store.snapshot()['battle_assist']
    box.setChecked(False)
    assert window.store.snapshot()['ui']['game_overlays'] is False
    assert window.store.snapshot()['daily']==daily
    assert window.store.snapshot()['battle_assist']==assist
    box.setChecked(True)
    assert window.store.snapshot()['ui']['game_overlays'] is True


def test_legacy_config_starts_overlay_isolation_until_explicitly_enabled():
    from package.plugin_manager.store import default_config, validate_config
    raw=default_config()
    raw['ui'].pop('game_overlays')
    assert validate_config(raw)['ui']['game_overlays'] is False
    raw['ui']['game_overlays']=True
    assert validate_config(raw)['ui']['game_overlays'] is True


def _wheel(widget, delta=-120):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    point=widget.rect().center()
    event=QWheelEvent(QPointF(point),QPointF(widget.mapToGlobal(point)),QPoint(),QPoint(0,delta),
        Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier,Qt.ScrollPhase.NoScrollPhase,False)
    QApplication.sendEvent(widget,event)


@pytest.mark.parametrize('kind',['integer','decimal','combo','date','time','slider','dial'])
def test_wheel_scrolls_page_until_editor_is_clicked(app, kind):
    from PySide6.QtCore import QDate,QTime,QPoint,Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QWidget,QVBoxLayout,QScrollArea,QDoubleSpinBox,QComboBox,
        QDateEdit,QTimeEdit,QSlider,QDial,QAbstractSpinBox)
    from package.plugin_manager.wheel_focus import install_wheel_focus_guard
    install_wheel_focus_guard()
    area=QScrollArea();area.resize(420,240);area.setWidgetResizable(True)
    content=QWidget();layout=QVBoxLayout(content)
    editor={'integer':QSpinBox,'decimal':QDoubleSpinBox,'combo':QComboBox,'date':QDateEdit,
            'time':QTimeEdit,'slider':QSlider,'dial':QDial}[kind]()
    if kind=='combo':editor.addItems(['A','B','C']);editor.setCurrentIndex(1);editor.setEditable(True)
    elif kind=='date':editor.setDate(QDate(2026,10,31))
    elif kind=='time':editor.setTime(QTime(12,30))
    else:editor.setRange(0,100);editor.setValue(50)
    layout.addWidget(editor);layout.addSpacing(2000)
    area.setWidget(content);area.show();app.processEvents()
    value=lambda: editor.currentIndex() if kind=='combo' else (
        editor.dateTime().toMSecsSinceEpoch() if kind in ('date','time') else editor.value())
    try:
        assert editor.focusPolicy()==Qt.FocusPolicy.ClickFocus
        before=value()
        _wheel(editor);app.processEvents()
        assert value()==before
        assert area.verticalScrollBar().value()>0
        area.verticalScrollBar().setValue(0);app.processEvents()
        target=editor.lineEdit() if isinstance(editor,(QAbstractSpinBox,QComboBox)) else editor
        QTest.mouseClick(target,Qt.MouseButton.LeftButton,pos=QPoint(12,target.height()//2))
        app.processEvents()
        assert editor.hasFocus()
        before=value();_wheel(editor,120);app.processEvents()
        assert value()!=before
        assert area.verticalScrollBar().value()==0
    finally:
        area.close();area.deleteLater();app.processEvents()


def test_clicking_elsewhere_disarms_a_previously_clicked_editor(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget,QVBoxLayout,QPushButton
    from package.plugin_manager.wheel_focus import install_wheel_focus_guard
    install_wheel_focus_guard()
    page=QWidget();layout=QVBoxLayout(page);editor=QSpinBox();button=QPushButton('Other')
    layout.addWidget(editor);layout.addWidget(button);page.show();app.processEvents()
    try:
        QTest.mouseClick(editor.lineEdit(),Qt.MouseButton.LeftButton)
        QTest.mouseClick(button,Qt.MouseButton.LeftButton)
        before=editor.value();_wheel(editor,120)
        assert editor.value()==before and not editor.hasFocus()
    finally:page.close();page.deleteLater();app.processEvents()


def test_all_window_editors_use_click_focus_and_scrollbars_are_exempt(window, app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget,QAbstractSpinBox,QComboBox,QAbstractSlider,QScrollBar
    window.show();app.processEvents()
    editors=[w for w in window.findChildren(QWidget) if isinstance(w,(QAbstractSpinBox,QComboBox,QAbstractSlider))
             and not isinstance(w,QScrollBar)]
    assert len(editors)>15
    assert all(w.focusPolicy()==Qt.FocusPolicy.ClickFocus for w in editors)


def test_open_combo_popup_still_scrolls_its_list(app):
    from PySide6.QtWidgets import QComboBox
    from package.plugin_manager.wheel_focus import install_wheel_focus_guard
    install_wheel_focus_guard()
    combo=QComboBox();combo.setEditable(True);combo.setMaxVisibleItems(3)
    combo.addItems([str(i) for i in range(60)]);combo.show();app.processEvents();combo.showPopup();app.processEvents()
    try:
        view=combo.view();assert view.isVisible()
        _wheel(view.viewport());app.processEvents()
        assert view.verticalScrollBar().value()>0
    finally:combo.hidePopup();combo.close();combo.deleteLater();app.processEvents()
