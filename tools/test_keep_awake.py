"""托管时防熄屏：只在 Mac、接电源、托管运行三者同时满足时阻止熄屏。不启动真的 caffeinate。"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from package.plugin_manager import keep_awake  # noqa: E402
from package.plugin_manager.keep_awake import KeepAwake  # noqa: E402
from package.plugin_manager.store import default_config, validate_config  # noqa: E402


class Process:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def wait(self, timeout=None):
        return self.code


def build(ac=True, supported=True):
    env = SimpleNamespace(ac=ac, now=100.0, spawned=[])

    def spawn():
        env.spawned.append(Process())
        return env.spawned[-1]
    env.keep = KeepAwake(supported=supported, on_ac=lambda: env.ac, spawn=spawn, clock=lambda: env.now)
    return env


def test_only_blocks_while_hosting_on_ac():
    env = build()
    env.keep.update(False)
    assert not env.spawned
    env.keep.update(True)
    env.keep.update(True)
    env.now += 60
    env.keep.update(True)
    assert env.keep.active and len(env.spawned) == 1, '运行期间只有一个 caffeinate'
    env.keep.update(False)
    assert not env.keep.active and env.spawned[0].code is not None
    env.keep.update(True)
    assert env.keep.active and len(env.spawned) == 2, '重新开始托管立即生效'
    env.keep.release()
    assert not env.keep.active


def test_battery_never_blocks_and_follows_power_changes():
    env = build(ac=False)
    env.keep.update(True)
    assert not env.spawned
    env.ac = True
    env.now += 5
    env.keep.update(True)
    assert env.keep.active, '插上电源后开始阻止'
    env.ac = False
    env.now += 5
    env.keep.update(True)
    assert not env.keep.active, '拔掉电源后放开'


def test_restarts_when_killed_and_survives_launch_failure():
    env = build()
    env.keep.update(True)
    env.spawned[0].code = 1
    env.now += 5
    env.keep.update(True)
    assert env.keep.active and len(env.spawned) == 2

    def fail():
        raise OSError('missing')
    broken = KeepAwake(supported=True, on_ac=lambda: True, spawn=fail)
    broken.update(True)
    assert not broken.active


def test_other_platforms_do_nothing():
    env = build(supported=False)
    env.keep.update(True)
    assert not env.spawned


@pytest.mark.parametrize('battery,expected', [
    (None, True), (SimpleNamespace(power_plugged=True), True),
    (SimpleNamespace(power_plugged=False), False), (SimpleNamespace(power_plugged=None), False)])
def test_power_source(monkeypatch, battery, expected):
    monkeypatch.setattr(keep_awake.psutil, 'sensors_battery', lambda: battery, raising=False)
    assert keep_awake.on_ac_power() is expected


def test_caffeinate_is_bound_to_this_process(monkeypatch):
    calls = []
    monkeypatch.setattr(keep_awake.subprocess, 'Popen', lambda args, **kw: calls.append(args))
    keep_awake._caffeinate()
    assert calls == [['/usr/bin/caffeinate', '-di', '-w', str(os.getpid())]]


def test_setting_defaults_off_and_is_validated():
    config = default_config()
    assert config['ui']['keep_awake_on_ac'] is False
    config['ui'].pop('keep_awake_on_ac')
    assert validate_config(config)['ui']['keep_awake_on_ac'] is False, '旧配置升级后默认关闭'
    config['ui']['keep_awake_on_ac'] = 1
    with pytest.raises(ValueError):
        validate_config(config)


@pytest.fixture(scope='module')
def app():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_global_switch_saves_immediately_and_only_shows_on_mac(app, tmp_path, monkeypatch):
    from package.plugin_manager.panels import GlobalPanel
    from package.plugin_manager.store import PluginConfigStore
    store = PluginConfigStore(tmp_path / 'plugins.json')
    monkeypatch.setattr(sys, 'platform', 'darwin')
    panel = GlobalPanel(store)
    assert panel.form.labelForField(panel.keep_awake) is not None
    panel.keep_awake.setChecked(True)
    assert PluginConfigStore(store.path).snapshot()['ui']['keep_awake_on_ac'] is True
    monkeypatch.setattr(sys, 'platform', 'win32')
    assert GlobalPanel(store).keep_awake.isHidden()


def test_runtime_follows_hosting_state_and_switch():
    from package.plugin_manager.runtime import PluginRuntime
    seen, ui = [], {'keep_awake_on_ac': True}
    fake = SimpleNamespace(state=SimpleNamespace(closing=False), _observe_restart_tasks=lambda: None,
                           keep_awake=SimpleNamespace(update=seen.append), automation=SimpleNamespace(running=True),
                           window=SimpleNamespace(store=SimpleNamespace(snapshot=lambda _key: {'ui': ui})))
    PluginRuntime._schedule_poll(fake)
    ui['keep_awake_on_ac'] = False
    PluginRuntime._schedule_poll(fake)
    ui['keep_awake_on_ac'], fake.automation.running = True, False
    PluginRuntime._schedule_poll(fake)
    assert seen == [True, False, False]
