// 日常「堵门玩法」自己进的那一局临时接管自动堵门，与玩家的 PVE辅助 开关互不影响。
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const read=f=>fs.readFileSync(path.join(__dirname,'../package',f),'utf8');
const BOOK=110300;

function setup({gateFails=false}={}){
  let clock=1000,interval=null,worlds=[];
  const log=[];
  const modules={
    'battle-manager.ts':{BattleManager:{ins:{getBattles:()=>worlds}}},'system-card-logic.ts':{SystemCardLogic:class{}},
    'configs.ts':{},'types-battle.ts':{BattleState:{Running:1,KO:6}},'vector2.ts':{Vector2:class{}},'battle-const.ts':{BattleConst:{}},
    'battle-helper.ts':{battleHelper:{isFrameSyncType:()=>false,isServerResultPvpType:()=>false,getLocalHeroIndex:()=>undefined}},
    'comp-hero.ts':{},'boos-line-cut.ts':{},cc:{}};
  const g={console:{info(){},error:console.error},UIManager:{ins:{}},System:{import:async n=>{
    n=n.split('/').pop();if(gateFails && n==='boos-line-cut.ts')throw Error('模块缺失');return modules[n];}}};
  const ctx={console,Date:{now:()=>clock},setInterval:f=>(interval=f,1),clearInterval:()=>{interval=null;},
    createGateRuntime:()=>({tick:b=>{b.gate=true;log.push('tick');},close:(b,why)=>{if(b.gate){b.gate=null;log.push('close:'+why);}},confirm(){},status:()=>({})})};
  vm.createContext(ctx);
  vm.runInContext(read('plugin_manager/battle_assist_runtime.js')+'\n'+read('daily_tasks/pve_daily.js')+
    '\nthis.assist=createBattleAssistRuntime;this.daily=createPveDailyRuntime;',ctx);
  const api=g.__e0e1BattleAssist=ctx.assist(g,false);
  g.__e0e1PluginRuntime={ensure:async()=>api};
  const world=type=>{
    const system={specialCardList:[{cardId:BOOK,cd:0}],onTick(){},canUseSpecialCard:()=>true};
    const signal={on(){},off(){}};
    return {system,options:{battleData:{type,id:'t'}},battleState:{curState:1},battleTime:{battleTime:1,timeScale:1},
      systemManager:{getSystem:()=>system},battleSignal:{battleUseSkill:signal,showBossWaitDieLine:signal,phaseMaxWave:signal},getFightHero:()=>({})};
  };
  return {api,g,ctx,log,world,enter(w){worlds=[w];interval?.();},leave(){worlds=[];interval?.();},
    advance(ms){clock+=ms;interval?.();},timer:()=>interval,flush:()=>new Promise(r=>setImmediate(r))};
}

(async()=>{
  // PVE辅助全关：接管后照常出牌，归还后停手并撤掉定时器。
  {
    const t=setup();await t.api.configure({enabled:false,gate_auto:false,books:{}});
    await t.api.holdGate(true);
    const w=t.world(27);t.enter(w);w.system.onTick(.1);
    assert.deepEqual(t.log,['tick']);
    assert.equal(t.api.gateConfigured(),false,'不改玩家开关');
    assert.equal(t.api.speedAllowed(w),false,'不顺带打开其它功能');
    // 对局中玩家改动或重新下发设置，不影响日常这一局。
    await t.api.configure({enabled:false,gate_auto:false,books:{}});w.system.onTick(.1);
    assert.deepEqual(t.log,['tick','tick']);
    await t.api.holdGate(false);
    assert.equal(t.api.resourceStatus().worlds,0);assert.equal(t.timer(),null);
  }
  // 战场结束自动归还，之后手动进场不接管。
  {
    const t=setup();await t.api.configure({enabled:true,gate_auto:false,books:{}});
    await t.api.holdGate(true);
    t.enter(t.world(6));t.leave();await t.flush();
    const manual=t.world(6);t.enter(manual);manual.system.onTick(.1);
    assert.deepEqual(t.log,[]);
  }
  // 点了挑战但没进战斗：一分钟后自动归还。
  {
    const t=setup();await t.api.holdGate(true);
    t.advance(59000);assert.ok(t.timer());
    t.advance(2000);await t.flush();assert.equal(t.timer(),null);
  }
  // 玩家自己开着自动堵门：归还后手动对局仍接管。
  {
    const t=setup();await t.api.configure({enabled:true,gate_auto:true,books:{}});
    await t.api.holdGate(true);await t.api.holdGate(false);
    const w=t.world(10);t.enter(w);w.system.onTick(.1);
    assert.deepEqual(t.log,['tick']);assert.equal(t.api.gateConfigured(),true);
  }
  // 诡道深渊进场：先接管再点挑战；接管失败或状态变化都不点，并且归还。
  for(const mode of ['ok','gate-fail','changed']){
    const t=setup({gateFails:mode==='gate-fail'}),{g,ctx,api}=t;
    await api.configure({enabled:false,gate_auto:false,books:{}});
    const level={stagePointId:8220602,unlock:true,pass:false,tabDesc:''};
    const stage={seasonStageId:1,unlock:true,seasonStageLevelInfoList:[level]};
    const m={isOpen:()=>true,gdSeasonStage:{ticket:3},getSeasonStageAreaList:()=>[{unlock:true,seasonStageInfoList:[stage]}]};
    const cfg={MainUI:'MainUI',SeasonMainGatherUI:'Gather',SeasonStageUI:'Stage',SeasonStagePreviewUI:'Preview'};
    const pages={MainUI:{view:{button_season:'season'}},Gather:{onBtnSeasonPveClick(){}},Stage:{},
      Preview:{view:{btn_challenge:'challenge'},seasonStageInfo:stage,selectIdx:0}};
    const clicks=[];g.ROLE={id:7};
    const h={ui:()=>({findOpen:c=>pages[c],open(){}}),configuration:()=>({cfg,defs:{}}),home:async()=>{},wait:async f=>f(),
      waitPage:async c=>pages[c],click:async b=>{clicks.push([b,!!t.timer()]);}};
    const daily=ctx.daily(g,h,{mod:()=>m,bound:async b=>b,active:x=>!!x});
    if(mode==='changed'){const hold=api.holdGate;api.holdGate=async on=>{await hold(on);if(on)m.gdSeasonStage.ticket=0;};}
    const start=daily.dispatch('routine_pve_start',{kind:'abyss',role:'7',stage:8220602});
    if(mode==='ok'){
      assert.equal((await start).state,'running');
      assert.deepEqual(clicks.at(-1),['challenge',true],'点挑战时已接管');
      await daily.dispatch('routine_pve_stop',{kind:'abyss'});
    }else await assert.rejects(start,e=>e.status==='rejected');
    await t.flush();
    if(mode!=='ok')assert.ok(!clicks.some(c=>c[0]==='challenge'),mode);
    assert.equal(t.timer(),null,mode+' 后已归还');
  }
  console.log('PASS 日常堵门：不依赖 PVE辅助 开关、不改玩家设置、结束/停止/失败/超时归还、接管失败不进场');
})().catch(e=>{console.error(e);process.exitCode=1;});
