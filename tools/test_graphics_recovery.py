"""绘图环境丢失恢复：确认、停任务、游戏内重启、接着托管，以及失败时两个平台各自的处理。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from package.plugin_manager import graphics_recovery as module  # noqa: E402
from package.plugin_manager.graphics_recovery import GraphicsRecovery  # noqa: E402


def build(lost=True, result=True):
    env = SimpleNamespace(now=0, lost=lost, restarts=[], result=result)

    async def check():
        if isinstance(env.lost, Exception):
            raise env.lost
        return env.lost

    async def restart():
        env.restarts.append(env.now)
        return env.result
    env.recovery = GraphicsRecovery(check, restart, clock=lambda: env.now)
    return env


async def tick(env, seconds, session='a', **kw):
    end = env.now + seconds
    while env.now < end:
        if env.recovery.due():
            await env.recovery.poll(session, **kw)
        env.now += 1


def test_confirms_three_times_then_restarts_once_with_cooldown():
    async def run():
        env = build()
        await tick(env, 10)
        assert not env.restarts and env.recovery.active
        await tick(env, 100)
        assert env.restarts == [10] and not env.recovery.active
        await tick(env, 220, session='b')
        assert len(env.restarts) == 2, '新会话再次丢失，冷却后仍能恢复'
    asyncio.run(run())


@pytest.mark.parametrize('lost', [False, None])
def test_healthy_or_unknown_never_restarts(lost):
    env = build(lost=lost)
    asyncio.run(tick(env, 60))
    assert not env.restarts and not env.recovery.active


def test_one_good_sample_or_new_session_resets_confirmation():
    async def run():
        env = build()
        await tick(env, 10)
        env.lost = False
        await tick(env, 5)
        env.lost = True
        await tick(env, 10)
        await tick(env, 10, session='b')
        assert not env.restarts
        env.lost = TimeoutError()
        with pytest.raises(TimeoutError):
            await env.recovery.poll('b')
        assert not env.recovery.active, '查不到结果不算丢失'
    asyncio.run(run())


def test_failed_restart_is_not_repeated_in_same_session():
    async def run():
        env = build(result=False)
        await tick(env, 1000)
        assert len(env.restarts) == 1
        env.result = True
        await tick(env, 20, session='b')
        assert len(env.restarts) == 2
    asyncio.run(run())


@pytest.mark.parametrize('kw', [{'kicked': True}, {'closing': True}])
def test_kick_and_shutdown_never_restart(kw):
    env = build()
    asyncio.run(tick(env, 60, **kw))
    assert not env.restarts


@pytest.mark.skipif(not shutil.which('node'), reason='需要 node')
def test_page_expressions():
    script = """const run=(s,g)=>new Function('globalThis','setTimeout','return '+s)(g,f=>f());
const [lost,restart]=JSON.parse(process.argv[1]);const cc=v=>({director:{root:{device:{gl:{isContextLost:()=>v}}}}});const calls=[];
const wx={restartMiniProgram:o=>calls.push(o)};
console.log(JSON.stringify([run(lost,{cc:cc(true)}),run(lost,{GameGlobal:{cc:cc(false)}}),run(lost,{}),run(lost,{cc:{director:{}}}),
run(restart,{wx}),run(restart,{wx:{}}),calls]));"""
    out = subprocess.run(['node', '-e', script, json.dumps([module.LOST_EXPRESSION, module.RESTART_EXPRESSION])],
                         capture_output=True, text=True, check=True, timeout=20)
    assert json.loads(out.stdout) == [True, False, None, None, True, False, [{'path': ''}]]


# ── 接到真实运行控制器 ──

@pytest.fixture(scope='module')
def app():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


async def hosted(tmp_path):
    from tools.test_plugin_runtime import make_controller, ready
    controller, service, transport, window = make_controller(tmp_path)
    window.store.update_task('energy', {'enabled': True})
    await ready(controller, service)
    assert controller.state.installed
    controller.blank_recovery = None
    controller.automation.pick = lambda now: None
    controller.automation.set_automation(True)
    return controller, service, transport


def speed_up(controller):
    original = controller._wait_until

    async def wait(check, timeout):
        return await original(check, min(timeout, 0.5))
    controller._wait_until = wait


def test_restart_stops_hosting_then_resumes_in_new_session(app, tmp_path):
    async def run():
        c, service, transport = await hosted(tmp_path)
        old = c.state.installed
        seen = []

        async def restart():
            seen.append((c.automation.running, c.automation.busy, bool(c.state.blocked)))
            transport.session_id = 'new-session'
            service.update(miniapp_epoch=2)
            return True
        transport.restart_in_game = restart
        assert await c._restart_lost_graphics() is True
        assert seen == [(False, False, True)], '重启前任务已收尾，且不会再开始新任务'
        for _ in range(4):
            await c.poll()
        assert c.state.installed == 'new-session' != old
        assert not c.state.blocked and c.automation.running, '新会话自动接着托管'
    asyncio.run(run())


@pytest.mark.parametrize('accepted', [True, False])
def test_failure_without_window_fallback_keeps_background_hosting(app, tmp_path, accepted):
    async def run():
        c, _service, transport = await hosted(tmp_path)
        speed_up(c)

        async def restart():
            return accepted
        transport.restart_in_game = restart
        assert await c._restart_lost_graphics() is False
        assert not c.state.blocked and c.automation.running
        assert '手动' in c.window.action_label.text()
    asyncio.run(run())


@pytest.mark.parametrize('works', [True, False])
def test_failure_on_windows_uses_window_reopen(app, tmp_path, works):
    async def run():
        c, _service, transport = await hosted(tmp_path)
        speed_up(c)
        c.blank_recovery = SimpleNamespace(reason='', restarting=False, next_restart=0, next_check=0)
        calls = []

        async def restart():
            return False

        async def reopen():
            calls.append(c.blank_recovery.restarting)
            if not works:
                raise RuntimeError('窗口被遮挡')
        transport.restart_in_game, c._restart_blank_game = restart, reopen
        assert await c._restart_lost_graphics() is works
        assert calls == [True] and not c.blank_recovery.restarting
        assert c.automation.running is (not works), '窗口重开也失败时，旧会话继续后台托管'
    asyncio.run(run())


def test_user_stop_during_restart_is_respected(app, tmp_path):
    async def run():
        c, _service, transport = await hosted(tmp_path)
        speed_up(c)

        async def restart():
            c._on_automation_requested(False)
            return False
        transport.restart_in_game = restart
        assert await c._restart_lost_graphics() is False
        assert not c.automation.running
    asyncio.run(run())


def test_schedule_uses_switch_and_pauses_screenshot_detection():
    from package.plugin_manager.runtime import PluginRuntime

    async def run(enabled, confirming):
        jobs = []

        async def noop(*_args):
            pass

        async def mark(name):
            jobs.append(name)
        fake = SimpleNamespace(
            state=SimpleNamespace(closing=False, installed='a'), _observe_restart_tasks=lambda: None,
            keep_awake=SimpleNamespace(update=lambda _on: None), automation=SimpleNamespace(running=False, busy=False),
            desire=SimpleNamespace(busy=False),
            window=SimpleNamespace(store=SimpleNamespace(snapshot=lambda _key: {'ui': {'blank_recovery': enabled}})),
            _controls_job=None, _recovery_job=None, _graphics_job=None, _poll_job=None,
            _sync_optional_controls=noop, poll=noop,
            _check_blank_game=lambda _active: mark('截图'), _check_graphics=lambda: mark('绘图'),
            graphics_recovery=SimpleNamespace(active=confirming, due=lambda: True),
            blank_recovery=SimpleNamespace(observe=lambda _a: None, next_check=0, next_restart=0, restarting=False))
        PluginRuntime._schedule_poll(fake)
        await asyncio.sleep(0)
        return jobs
    assert sorted(asyncio.run(run(True, False))) == ['截图', '绘图']
    assert asyncio.run(run(True, True)) == ['绘图']
    assert asyncio.run(run(False, False)) == []
