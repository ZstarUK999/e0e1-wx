import asyncio
import os
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from package.daily_tasks.pet_fodder import next_fodder_merge,PetFodderTask,PadCounter,pad_path
from package.daily_tasks.scheduler import ExecutionUncertain
from package.plugin_manager.store import PluginConfigStore,default_config,validate_config
from package.plugin_manager.window import PluginWindow

def ctx(**params):
    return SimpleNamespace(stop_requested=lambda:False,task=SimpleNamespace(params=params))

def pet(id,progress,quality=2,eligible=True,cap=None):
    return dict(id=id,progress=progress,quality=quality,eligible=eligible,cap=cap or (8 if quality==2 else 10))

@pytest.mark.parametrize('pets,expected',[
    # Highest level first, so only one seven grows at a time and singles stay available.
    ([pet(1,0),pet(2,0),pet(3,1),pet(4,1)],(3,4)),
    ([pet(1,0),pet(2,1),pet(3,1)],(2,3)),
    ([pet(1,0),pet(2,0),pet(3,3),pet(4,3)],(3,4)),
    # Animal realm (8): 7 takes only a single; a 3 would overflow, so build another seven instead.
    ([pet(1,7),pet(2,3),pet(3,3)],(2,3)),
    # The top-up selects the low pet and sacrifices the seven into it (0+7 fills 8).
    ([pet(1,7),pet(2,1),pet(3,0),pet(4,0)],(3,1)),
    # Hungry-ghost realm (10): the seven is sacrificed only once, into an exact filler.
    # Missing filler is built from cheap pieces first; each of those can break early.
    ([pet(1,7,3),pet(2,0,3),pet(3,1,3),pet(4,3,3)],(3,2)),
    ([pet(1,7,3),pet(2,0,3),pet(3,0,3),pet(4,0,3)],(2,3)),
    ([pet(1,7,3),pet(2,2,3),pet(3,0,3)],(2,1)),
    ([pet(1,8,3),pet(2,0,3),pet(3,0,3)],(2,3)),
    ([pet(1,8,3),pet(2,1,3),pet(3,0,3)],(2,1)),
    ([pet(1,9,3),pet(2,1,3),pet(3,0,3)],(3,1)),
    ([pet(1,7,3),pet(2,3,3),pet(3,3,3)],(2,3)),
    # Legacy over-full lamp stays the target and takes the cheapest pet; never another seven.
    ([pet(1,8),pet(2,3),pet(3,0)],(1,3)),
    ([pet(1,11),pet(2,3)],(1,2)),
    ([pet(1,8),pet(2,7)],None),
    ([pet(1,7),pet(2,0,3),pet(3,0,3)],(2,3)),
    ([pet(1,0,4),pet(2,0,4),pet(3,0,3),pet(4,0,3)],(3,4)),
    ([pet(1,0,5),pet(2,0,5)],None),
    ([pet(1,0,eligible=False),pet(2,0)],None),
    ([pet(1,0),pet(2,1),pet(3,3)],None),
    ([dict(pet(1,0),cap=None),dict(pet(2,0),cap=None)],None),
])
def test_pair_order(pets,expected):
    result=next_fodder_merge(pets)
    assert (result['target_id'],result['material_id'])==expected if expected else result is None

def test_singles_fill_each_lamp_exactly_and_break_through_without_overflow():
    class Game:
        def __init__(self):
            counts={2:10,3:12,4:12};ids=iter(range(1,100))
            self.pets={i:p for q,n in counts.items() for p in [pet(next(ids),0,q) for _ in range(n)] for i in [p['id']]}
            self.actions=[]
        async def home(self):pass
        async def pet_fodder_state(self):return {'pets':[dict(p) for p in self.pets.values()]}
        async def pet_fodder_merge(self,pair):
            a,b=self.pets[pair['target_id']],self.pets.pop(pair['material_id']);self.actions.append(pair)
            # No random luck here: only the guaranteed breakthrough of the sacrifice that fills the lamp.
            filled=a['progress']+b['progress']+1
            assert filled<=a['cap'],'lamp overflow'
            advanced=filled>=a['cap']
            if advanced:a.update(quality=a['quality']+1,progress=0,cap=10)
            else:a['progress']=filled
            return {'confirmed':True,'advanced':advanced}
    async def run():
        g=Game();result=await PetFodderTask(g).run(ctx(pad_streak=0))
        assert result.status=='success'
        # 9 animal singles fill one lamp (8) -> 1 hungry ghost; 11 of 12+1 hungry ghosts -> 1 human;
        # 11 of 12+1 humans -> 1 hell. Two leftover singles per realm pair into a one.
        assert sorted((p['quality'],p['progress']) for p in g.pets.values())==[(2,0),(3,1),(4,1),(5,0)]
        animal=[(p['target_progress'],p['material_progress']) for p in g.actions if p['quality']==2]
        assert animal==[(0,0),(0,0),(1,1),(0,0),(0,0),(1,1),(3,3),(0,7)]
        ghost=[(p['target_progress'],p['material_progress']) for p in g.actions if p['quality']==3]
        assert ghost==[(0,0),(0,0),(1,1),(0,0),(0,0),(1,1),(3,3),(0,0),(1,0),(2,7),(0,0)]
        assert next_fodder_merge(list(g.pets.values())) is None
    asyncio.run(run())

def test_unknown_receipt_stops_without_a_second_merge():
    class Game:
        calls=0
        async def home(self):pass
        async def pet_fodder_state(self):return {'pets':[pet(1,0),pet(2,0)]}
        async def pet_fodder_merge(self,pair):self.calls+=1;return {'confirmed':False}
    async def run():
        g=Game()
        with pytest.raises(ExecutionUncertain):await PetFodderTask(g).run(ctx())
        assert g.calls==1
    asyncio.run(run())

class LuckGame:
    """Scripted luck: outcomes[i] says whether the i-th lamp-not-full sacrifice breaks through early."""
    def __init__(self,singles,outcomes=()):
        self.pets={i:pet(i,0) for i in range(1,singles+1)};self.outcomes=list(outcomes);self.actions=[];self.homes=0
    async def home(self):self.homes+=1
    async def pet_fodder_state(self):return {'pets':[dict(p) for p in self.pets.values()]}
    async def pet_fodder_merge(self,pair):
        a,b=self.pets[pair['target_id']],self.pets.pop(pair['material_id']);self.actions.append(pair)
        filled=a['progress']+b['progress']+1
        advanced=filled>=a['cap'] or (self.outcomes.pop(0) if self.outcomes else False)
        if advanced:a.update(quality=3,progress=0,cap=10)
        else:a['progress']=filled
        return {'confirmed':True,'advanced':advanced}

def test_pad_pauses_after_streak_and_resumes_after_reset(tmp_path):
    async def run():
        path=tmp_path/'pet-fodder-pad.json';g=LuckGame(30);task=PetFodderTask(g,path)
        result=await task.run(ctx(pad_streak=5))
        assert len(g.actions)==5 and '垫子已满' in result.message and '连续5次' in result.message
        assert PadCounter(path).misses==5
        # Paused: no page is opened and nothing is merged until the pad is cleared.
        homes=g.homes;result=await PetFodderTask(g,path).run(ctx(pad_streak=5))
        assert result.status=='waiting' and '垫子已满' in result.message and g.homes==homes and len(g.actions)==5
        # Raising the limit resumes; clearing from the panel resumes as well.
        await PetFodderTask(g,path).run(ctx(pad_streak=7));assert len(g.actions)==7 and PadCounter(path).misses==7
        # After clearing: 0+7 fills the lamp and breaks through (not counted), then 5 misses.
        PadCounter(path).reset();await task.run(ctx(pad_streak=5));assert len(g.actions)==13
        assert (g.actions[7]['target_progress'],g.actions[7]['material_progress'])==(0,7)
    asyncio.run(run())

def test_early_breakthrough_clears_pad_and_full_lamp_is_not_counted(tmp_path):
    async def run():
        path=tmp_path/'pad.json'
        # 6 singles give 4 sacrifices: 3 misses, then an early breakthrough clears the pad.
        g=LuckGame(6,[False,False,False,True]);await PetFodderTask(g,path).run(ctx())
        assert PadCounter(path).misses==0
        # 10 singles: 7 sacrifices build a seven (all misses); 0+7 fills the lamp and breaks through,
        # which neither counts nor clears the pad.
        g=LuckGame(10);result=await PetFodderTask(g,path).run(ctx(pad_streak=9))
        assert len(g.actions)==8 and g.actions[-1]['material_progress']==7 and PadCounter(path).misses==7
        assert '垫子7/9' in result.message
        g=LuckGame(10);result=await PetFodderTask(g,tmp_path/'off.json').run(ctx(pad_streak=0))
        assert len(g.actions)==8 and '垫子7（不暂停）' in result.message
    asyncio.run(run())

def test_pad_reset_is_not_overwritten_by_stale_count(tmp_path):
    path=tmp_path/'pad.json';a=PadCounter(path);b=PadCounter(path)
    a.record(False);a.record(False);assert b.misses==2
    b.reset();a.record(False);assert PadCounter(path).misses==1
    path.write_text('not json',encoding='utf-8');assert PadCounter(path).misses==0

@pytest.mark.parametrize('params,ok',[({},True),({'pad_streak':0},True),({'pad_streak':999},True),
    ({'pad_streak':-1},False),({'pad_streak':1000},False),({'pad_streak':True},False),({'pad_streak':'10'},False),({'max_quality':5},False)])
def test_pad_streak_validation(params,ok):
    config=default_config();assert config['daily']['tasks']['pet_fodder']['params']=={'pad_streak':10}
    config['daily']['tasks']['pet_fodder']['params']=params
    if ok:validate_config(config)
    else:
        with pytest.raises(ValueError):validate_config(config)

def test_panel_saves_pad_streak_and_clears_pad(tmp_path):
    from package.plugin_manager.panels import TaskPanel
    app=QApplication.instance() or QApplication([])
    store=PluginConfigStore(tmp_path/'plugins.json');counter=PadCounter(pad_path(store.path))
    for _ in range(4):counter.record(False)
    panel=TaskPanel(store,'pet_fodder');assert panel.pad_status.text()=='当前垫子：4/10'
    assert panel.pad_timer.isActive() and panel.pad_timer.interval()==2000
    for _ in range(6):counter.record(False)
    panel.pad_timer.timeout.emit();assert panel.pad_status.text()=='当前垫子：10/10，已暂停，可手动献祭'
    panel.fields['params.pad_streak'].setValue(0);panel.save()
    assert store.snapshot()['daily']['tasks']['pet_fodder']['params']=={'pad_streak':0}
    panel.pad_reset.click();assert counter.misses==0 and panel.pad_status.text()=='当前垫子：0（不暂停）'
    panel.deleteLater();app.processEvents()

def test_config_migration_gui_and_scheduler_registration(tmp_path):
    app=QApplication.instance() or QApplication([]);old=default_config();old['daily']['tasks'].pop('pet_fodder')
    assert validate_config(old)['daily']['tasks']['pet_fodder']['enabled'] is False
    bad=default_config();bad['daily']['tasks']['pet_fodder']['params']={'max_quality':5}
    with pytest.raises(ValueError):validate_config(bad)
    store=PluginConfigStore(tmp_path/'pets.json');window=PluginWindow(store)
    panel=window.task_panels['pet_fodder'];panel.enabled.setChecked(True)
    assert PluginConfigStore(store.path).snapshot()['daily']['tasks']['pet_fodder']['enabled']
    assert window.items['pet_hatch'].text(0)=='鬼仆'
    from package.plugin_manager.automation import AutomationScheduler
    from package.plugin_manager.state import RuntimeState
    assert 'pet_fodder' in AutomationScheduler(object(),RuntimeState(),window).capabilities
    window.deleteLater();app.processEvents()
