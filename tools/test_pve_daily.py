import asyncio
from types import SimpleNamespace

from package.daily_tasks.pve_daily import PveDailyTask


class FakeTransport:
    def __init__(self, states, battles=None):
        self.states, self.battles, self.calls = states, list(battles or []), []

    async def call(self, op, payload):
        self.calls.append((op, payload))
        if op == "routine_pve_state":
            return dict(self.states[payload["kind"]], server_now=1000.0)
        if op == "routine_pve_start":
            return {"state": "running"}
        if op == "routine_pve_poll":
            return self.battles.pop(0)
        if op == "routine_pve_reward":
            return {"state": "done", "message": "已领奖"}
        if op == "routine_pve_stop":
            return {"state": "stopped"}
        raise AssertionError(op)


def run(task, params, force=False):
    ctx = SimpleNamespace(task=SimpleNamespace(params=params), stop_requested=lambda: False)
    return asyncio.run(task.run(ctx, force_trigger=force))


def make(tmp_path, states, battles=None):
    game = SimpleNamespace(transport=FakeTransport(states, battles))

    async def clock():
        return {"role_id": 7, "server_now": 1000.0}
    game.routine_clock = clock
    return PveDailyTask(game, tmp_path / "pve-daily"), game.transport


def ops(transport):
    return [op for op, _ in transport.calls]


async def _no_sleep(_):
    return None


def setup_module():
    import package.daily_tasks.pve_daily as module
    module.asyncio.sleep = _no_sleep


OFF = {"open": False}


def test_legion_fights_once_on_battle_day_then_waits_for_reward(tmp_path):
    states = {"legion": {"phase": "start", "war_id": 1, "fought": 0, "gate": True, "battle_end": 5000}}
    task, t = make(tmp_path, states, [{"state": "done", "win": True, "message": "鬼门关 胜利"}])
    result = run(task, {"legion": True, "abyss": False, "zhongkui": False})
    assert ops(t).count("routine_pve_start") == 1 and result.next_delay_seconds == 2
    t.calls.clear()
    result = run(task, {"legion": True, "abyss": False, "zhongkui": False})
    assert "routine_pve_start" not in ops(t) and result.next_delay_seconds >= 4000


def test_legion_manual_fight_counts_and_prepare_waits(tmp_path):
    task, t = make(tmp_path, {"legion": {"phase": "start", "war_id": 1, "fought": 1, "gate": True, "battle_end": 5000}})
    run(task, {"legion": True, "abyss": False, "zhongkui": False})
    assert "routine_pve_start" not in ops(t)
    task, t = make(tmp_path, {"legion": {"phase": "prepare", "war_id": 2, "gate": True, "battle_start": 9000}})
    result = run(task, {"legion": True, "abyss": False, "zhongkui": False})
    assert "routine_pve_start" not in ops(t) and result.next_delay_seconds >= 8000


def test_legion_reward_phase_claims(tmp_path):
    task, t = make(tmp_path, {"legion": {"phase": "reward", "war_id": 1, "result_claim": True, "rank_claim": True}})
    run(task, {"legion": True, "abyss": False, "zhongkui": False})
    assert ops(t).count("routine_pve_reward") == 1


def test_gate_off_never_enters(tmp_path):
    states = {"legion": {"phase": "start", "war_id": 1, "fought": 0, "gate": False},
              "abyss": {"open": True, "ticket": 3, "target": {"stage": 1, "star": 1}, "gate": False},
              "zhongkui": {"open": True, "state": 2, "cycle": "c", "point": 0, "gate": False}}
    task, t = make(tmp_path, states)
    run(task, {"legion": True, "abyss": True, "zhongkui": True})
    assert "routine_pve_start" not in ops(t)


def test_abyss_one_battle_per_round_and_stops_after_loss(tmp_path):
    states = {"abyss": {"open": True, "ticket": 3, "target": {"stage": 8220401, "star": 1}, "gate": True}}
    task, t = make(tmp_path, states, [{"state": "done", "win": True}, {"state": "done", "win": False, "message": "失败"}])
    params = {"legion": False, "abyss": True, "zhongkui": False}
    assert run(task, params).next_delay_seconds == 2
    assert run(task, params).next_delay_seconds == 2
    t.calls.clear()
    result = run(task, params)
    assert "routine_pve_start" not in ops(t) and "今天停止" in result.message


def test_abyss_keeps_tickets_when_nothing_left(tmp_path):
    task, t = make(tmp_path, {"abyss": {"open": True, "ticket": 4, "target": None, "gate": True}})
    result = run(task, {"legion": False, "abyss": True, "zhongkui": False})
    assert "routine_pve_start" not in ops(t) and "剩 4 张券" in result.message
    task, t = make(tmp_path, {"abyss": {"open": True, "ticket": 0, "target": {"stage": 1}, "gate": True}})
    run(task, {"legion": False, "abyss": True, "zhongkui": False})
    assert "routine_pve_start" not in ops(t)


def test_zhongkui_once_per_cycle_then_claims(tmp_path):
    states = {"zhongkui": {"open": True, "state": 2, "cycle": "c1", "point": 0, "gate": True, "end": 9000}}
    task, t = make(tmp_path, states, [{"state": "done", "win": False}])
    params = {"legion": False, "abyss": False, "zhongkui": True}
    run(task, params)
    assert ops(t).count("routine_pve_start") == 1
    states["zhongkui"].update(point=120, claimable=True)
    t.calls.clear()
    run(task, params)
    assert "routine_pve_start" not in ops(t) and "routine_pve_reward" in ops(t)
    states["zhongkui"].update(cycle="c2", point=0, claimable=False)
    t.battles.append({"state": "done", "win": True})
    run(task, params)
    assert ops(t).count("routine_pve_start") == 1


def test_manual_test_only_reads_state(tmp_path):
    states = {"legion": {"phase": "start", "fought": 0, "gate": True},
              "abyss": {"open": True, "ticket": 3, "target": {"stage": 1, "star": 1}, "stars": 1, "total": 9},
              "zhongkui": {"open": True, "state": 2, "point": 0}}
    task, t = make(tmp_path, states)
    result = run(task, {"legion": True, "abyss": True, "zhongkui": True}, force=True)
    assert set(ops(t)) == {"routine_pve_state"} and "诡道深渊" in result.message


def test_abyss_sweeps_once_after_challenges(tmp_path):
    sweep = {"available": True, "free": 3, "bought": 0, "costs": [200, 400, 600]}
    states = {"abyss": {"open": True, "ticket": 0, "target": {"stage": 1}, "gate": True, "sweep": sweep, "gold": 9000}}
    task, t = make(tmp_path, states)
    params = {"legion": False, "abyss": True, "zhongkui": False, "abyss_paid_sweeps": 2, "gold_reserve": 8000}
    run(task, params)
    assert [p for op, p in t.calls if op == "routine_pve_reward"] == [
        {"kind": "abyss", "paid": 2, "gold_reserve": 8000}]
    t.calls.clear()
    run(task, params)
    assert "routine_pve_reward" not in ops(t)


def test_abyss_no_sweep_without_free_or_paid(tmp_path):
    sweep = {"available": True, "free": 0, "bought": 0, "costs": [200, 400, 600]}
    states = {"abyss": {"open": True, "ticket": 0, "gate": True, "sweep": sweep, "gold": 100000}}
    task, t = make(tmp_path, states)
    run(task, {"legion": False, "abyss": True, "zhongkui": False, "abyss_paid_sweeps": 0})
    assert "routine_pve_reward" not in ops(t)
    task, t = make(tmp_path / "b", dict(abyss=dict(states["abyss"], gold=8100)))
    run(task, {"legion": False, "abyss": True, "zhongkui": False, "abyss_paid_sweeps": 3, "gold_reserve": 8000})
    assert "routine_pve_reward" not in ops(t)
