"""Shared lazy factory definitions for CDP and the statically compiled Douyin bridge."""
from pathlib import Path

from .battle_assist import battle_assist_active
from .build_info import current as build_info

ROOT=Path(__file__).resolve().parent
SOURCES={
    'friend_simulation': [('plugin_manager','friend_simulation.js')],
    'ui': [('daily_tasks','sweep_runtime.js')],
    'daily': [('daily_tasks','daily_runtime.js')],
    'routine': [('daily_tasks','routine_runtime.js')],
    'boss_daily': [('plugin_manager','pve_hand.js'), ('plugin_manager','boss_timing.js'), ('plugin_manager','pve_strategy.js'), ('plugin_manager','pve_ui.js'),
                   ('daily_tasks','boss_training.js'), ('daily_tasks','boss_runtime.js')],
    'gate_drill': [('daily_tasks','gate_drill.js')],
    'pve_daily': [('daily_tasks','pve_daily.js')],
    'desire': [('plugin_manager','desire_runtime.js')],
    'battle_assist': [('plugin_manager','pve_hand.js'), ('plugin_manager','pve_strategy.js'), ('plugin_manager','pve_ui.js'),
                      ('plugin_manager','stage_strategy.js'), ('plugin_manager','stage_reader.js'), ('plugin_manager','stage_log.js'), ('plugin_manager','gate_runtime.js'), ('plugin_manager','talisman_runtime.js'), ('plugin_manager','pve_assist_overlay.js'),('plugin_manager','battle_assist_runtime.js')],
    'automation_overlay': [('plugin_manager','automation_overlay.js')],
    'startup': [('plugin_manager','startup_cleanup.js')],
}
RETURNS={
    'friend_simulation': 'createFriendSimulation(g)',
    'ui': 'createEnergyRuntime(g)',
    'daily': 'createDailyRuntime',
    'routine': 'createRoutineRuntime',
    'boss_daily': 'createBossDailyRuntime',
    'gate_drill': 'createGateDrillRuntime',
    'pve_daily': 'createPveDailyRuntime',
    'desire': 'createDesireRuntime',
    'battle_assist': '(g.__e0e1BattleAssist=createBattleAssistRuntime(g, {allow_lantern_assist}))',
    'automation_overlay': '(g.__e0e1AutomationOverlay=createAutomationOverlay(g))',
    'startup': '()=>dismissStartupPage(g)',
}


def factory_source(name):
    source='\n'.join((ROOT.parent/folder/file).read_text(encoding='utf-8-sig') for folder,file in SOURCES[name])
    if name in ('boss_daily','battle_assist'):
        # 离线测试用的 CommonJS 导出不能写入宿主模块。
        source = 'const module = undefined;\n' + source
    result=RETURNS[name]
    if name=='battle_assist':
        result=result.format(allow_lantern_assist='false' if build_info().is_release else 'true')
    return 'function(g,resident){\n'+source+'\nreturn '+result+';}'


def operation_features(op,payload=None):
    if op=='configure':
        return ['battle_assist'] if battle_assist_active((payload or {}).get('battle_assist')) else []
    if op in ('identity','stop'):return []
    result=['ui']
    if op.startswith('routine_boss_'):result.extend(['routine','boss_daily'])
    elif op.startswith('routine_gate_'):result.extend(['routine','gate_drill'])
    # 日常进场后由自动堵门出牌：开局前要先注册，PVE辅助总开关关着也一样。
    elif op=='routine_pve_start':result.extend(['routine','pve_daily','battle_assist'])
    elif op.startswith('routine_pve_'):result.extend(['routine','pve_daily'])
    elif op.startswith('desire_'):result.append('desire')
    elif op.startswith(('routine_','market_','privilege_','legion_','cross_arena_','five_prison_','black_fog_',
                        'tomb_quick_','ghost_gate_','arena_rank_')):result.append('routine')
    elif op.startswith(('tomb_','arena_','free_summon','pet_hatch_','pet_fodder_')):result.append('daily')
    return result
