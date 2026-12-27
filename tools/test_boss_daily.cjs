// 假 Cocos UI 测试。只模拟按钮、页面与本地战场，不连接游戏。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let tick;
const src=['plugin_manager/pve_hand','plugin_manager/boss_timing','plugin_manager/pve_strategy','plugin_manager/pve_ui','daily_tasks/boss_training','daily_tasks/boss_runtime']
 .map(x=>fs.readFileSync('package/'+x+'.js','utf8')).join('\n');
const make=vm.runInNewContext(src+';createBossDailyRuntime',{setInterval:fn=>(tick=fn,1),clearInterval:()=>{}});
async function run(kind,type,source,stage,monster){
  const cfg={MainUI:'home',WorldBossUI:'spider',LegionShippingUI:'ship',LegionTheaterBossUI:'dragon',LegionTheaterSceneUI:'scene',FashionDetail:'fashion'};
  const pages={}, entry={view:{button_fight:{},node_red:{active:true},node_typeRunning:{active:true}},
    worldBossInfo:{activity:{bossId:stage}}};
  const world={options:{stageConfig:{id:stage,monster:kind==='ship'?monster:[monster]},battleData:{type}},
    battleSignal:{battleUseSkill:{on(fn){this.fn=fn},off(){this.fn=null}}},battleTime:{battleTime:1,battleDuration:300,timeScale:1},
    battleState:{curState:1},getLayerRoot(){},getHeroByHeroIndex(){return {}},
    sceneEntity:{getComponent:()=>({pickupMonsters:[{uuid:22,compMonster:{config:{id:monster}},transform:{position:{x:800,y:0}}}]})},
    systemManager:{getSystem:()=>({cardCombData:[]})}};
  const actions=[];
  const node={emit(){assert.fail('不应模拟触摸')}};
  const signals={
    useSkill:{emit(hi,skill,start,end,manual,id,uid){
      actions.push(id);
      assert.equal(end.x,800);
      assert.equal(manual,false);
      pages.battle.battleWorld.battleSignal.battleUseSkill.fn(hi,skill,start,end,manual,id,uid);
    }},
    playerAutoUseCard:{dispatch(hi,id){actions.push('refresh'+id)}}
  };
  Object.assign(world.battleSignal,signals);
  const system={onTick(){}}, originalTick=system.onTick;
  world.systemManager.getSystem=k=>k==='logic'?system:{cardCombData:[]};
  world.battleSignal.cardAddSync={on(fn){this.fn=fn},off(){this.fn=null}};
  const comp={inNormalCard:false,cardList:[],cardLogic:{cardCountForLimit:0,cardMaxCount:8,curCardCountDown:4,
    specialCardList:[{cardId:111100,cardLevel:8}],cardScore:new Map(),getModifiedSpecialCardCost:()=>new Map(),canUseSpecialCard:()=>true},
    specialCardList:[{cardId:111100,node,cd:0,blockTime:0,isEnough:true}]};
  const battle={battleWorld:world,view:{cardComp:comp}}, result={view:{btn_back:{}}};
  const b={BossBattleUI:'battle',BossBattleActivityUI:'battle',LegionShipBattleUI:'battle',
    BossBattleResultUI:'result',BossBattleCommonResultUI:'result',LegionShipBattleResultUI:'result'};
  const state={dayBattleNum:0};
  const activityHelper={getRunningWorldBoss:()=>({id:1,activityId:1003,dayTimes:3}),getWorldBossActivityInfo:()=>state};
  // 酆都战场：先进战场场景，再开首领界面；进场后才有本场角色数据。
  const scene={view:{button_close:{}}}, lines=new Map([[2,new Map([[104,{}]])],[5,new Map([[507,{}]])]]);
  const theater={stage:8,myBfId:'bf',myBfInfo:{bossBattleCnt:0},theaterCfg:{monster:5},joined:null,joins:0,
    isUnlock:()=>true,getCurrentStage:()=>[theater.stage?{id:theater.stage}:null,0],isBossStage:()=>theater.stage===8,
    getRoleInfo:(bf,id)=>bf==='bf' && id===42?theater.joined:undefined,getMyLegionField:()=>({lines}),
    openBattleFieldScene:async()=>{theater.joins++;theater.joined={bossBattleCnt:state.dayBattleNum};pages.scene=scene;},
    bossData:{isOpen:true,openBossUI(bf,legion,line,id){
      assert.deepEqual([bf,legion,line,id],['bf',9,5,507]);
      this.monsterId=id;pages.dragon=entry;
    }}};
  const ui={findOpen:k=>pages[k],get viewParams(){return Object.fromEntries(['scene','dragon'].filter(k=>pages[k]).map(k=>[k,{cfg:k,ui:pages[k],showing:true}]));},
    closeUI:async v=>{delete pages[v.cfg];},openAwaitLoad:async(k,id)=>{pages[k]=k==='fashion'?{fashionId:id,view:{btn_equip:equip}}:entry}}, equip={};
  const cc={Vec3:class{},Vec2:class{constructor(x,y){this.x=x;this.y=y}},EventTouch:class{},
    Node:{EventType:{TOUCH_START:'start',TOUCH_MOVE:'move',TOUCH_CANCEL:'cancel'}}};
  // 橙符会在读取手牌时检查鬼仆的被动技能，不能延后初始化鬼仆。
  world.getPetByHeroIndex=()=>({compPet:{config:{id:407},linkedEnergySkills:[]},
    compSkillAssistant:{allSkills:new Map([[340620,{}]])},getComponent:()=>null});
  comp.cardList.push({cardData:{cardState:1,cardId:21000,uid:88},skillId:21001});
  const data={SkillCfg:{getById:()=>({skillFunctionType:3})},
    SkillBookCfg:{getById:id=>({type:id===21000?1:2,elementalType:1,quality:4})},
    TheaterMonsterCfg:{list:[{id:104,type:1,group:5},{id:199,type:9,group:1,stageId:101},{id:507,type:9,group:5,stageId:101}]},
    FinalDayCfg:{getById:id=>id===101?{id,bossId:101,chance:3}:null},CommonBossCfg:{getById:id=>({id,monster:[monster]})}};
  const g={ROLE:{id:42,activity:{worldBoss:new Set([1003]),activityBoss:new Set()},legion:{legionId:9},legionShipping:{times:0}},
    System:{import:async()=>({SystemCardLogic:'logic',Vector2:cc.Vec2,BattleConst:{HERO_INIT_POS:{clone:()=>({})}},activityHelper,viewHelper:{battlePosToGlobal:(_,p)=>p},BattleState:{Running:1},CardItemState:{Common:1},
      battleHelper:{getLocalHeroIndex:()=>0,getEvolutionSkillId:()=>111145,battleSkillViewIndicatorFixBattlePos:p=>p}})}};
  const h={ui:()=>ui,configuration:()=>({cfg,cc,data}),battleCfg:async()=>b,home:async()=>{assert.ok(!pages.scene,'没退出战场就回大厅');if(kind==='dragon')delete pages.dragon;},bounded:x=>x,
    waitPage:async k=>pages[k],wait:async fn=>{const v=fn();assert.ok(v);return v;},click:async btn=>{
      if(btn===entry.view.button_fight){if(kind==='dragon'){delete pages.scene;delete pages.dragon;}pages.battle=battle;actions.push('fight');}
      else if(btn===result.view.btn_back){
        pages.home={};delete pages.result;actions.push('back');
        if(kind==='dragon'){await theater.openBattleFieldScene();theater.bossData.openBossUI('bf',9,5,507);}
      }
      else if(btn===scene.view.button_close){assert.ok(!pages.dragon,'先关首领界面');delete pages.scene;}
      else if(btn===equip){
        const id=pages.fashion.fashionId;
        actions.push('wear'+id);g.ROLE.fashion.onUse.set(1,id);delete pages.fashion;
      }
      else assert.fail('意外点击');
    }};
  const mod=name=>name==='LEGION_THEATER'?theater:({isUnlock:()=>true,isRed:()=>true,getState:()=>1,worldBossInfo:entry.worldBossInfo,
    isInCheckPoint:()=>false,legionShippingCfg:{challengeTimes:3},infoGD:{bossId:stage}});
  const api=make(g,h,{mod,bound:x=>x,active:x=>!!x,base:{configs:data,clock:{serverTime:Date.UTC(2026,11,20)}}});
  const args={kind,role:'42',day:'2026-12-20'};
  const call=name=>api.dispatch('routine_boss_'+name,args);
  const ten=new Map([[1,111100]]),other=new Map([[1,111500]]);
  const skill=g.ROLE.skill={equipSkill:ten,equipPlanId:2,equipSkillPlan:new Map([[1,{skill:ten}]])};
  assert.match((await call('prepare')).message,/未读取到天书方案 2/);
  skill.equipSkillPlan.set(2,{skill:other});
  assert.match((await call('prepare')).message,/方案 2 未装备十绝阵/);
  skill.equipSkillPlan.set(2,{skill:new Map()});
  assert.match((await call('prepare')).message,/为空或尚未加载/);
  assert.deepEqual(actions,[]);
  // 货舫复现旧栏为空但已选方案二装备十绝阵，蜘蛛走默认方案一，真龙走旧版。
  if(kind==='ship'){
    skill.equipSkill=new Map();
    skill.equipSkillPlan.set(2,{skill:new Map([[3,'111100']])});
  }else if(kind==='spider'){
    skill.equipPlanId=0;
    skill.equipSkill=other;
  }else g.ROLE.skill={equipSkill:ten};
  if(kind==='ship'){
    // 出战配置：鬼仆按种类、方案按编号核对，紫金翎必须穿戴；未设置的项不检查。
    const bag=new Map([[7,{cfgId:410,mergerCount:6}],[8,{cfgId:407,mergerCount:3}],[9,{cfgId:408,mergerCount:0}]]);
    Object.assign(g.ROLE,{pet:{fightId:7,bag,formation:{planOnUsed:1,linkedSkill:new Map([[1,new Map([[2,9],[1,8]])]])}},
      desire:{planOnUsed:0,plan:new Map([[0,{}],[1,{}]])},magic:{onUseMagic:5,onUsePlan:2,plan:new Map([[1,{}],[2,{name:'贪财'}]])},
      artifactDesire:{planOnUsed:1,plan:new Map([[1,{}]])},fashion:{onUse:new Map([[1,1002]]),level:new Map()}});
    const fashion={1002:{id:1002,partType:1,name:'恶鬼夜叉'},1003:{id:1003,partType:1,name:'紫金翎'},2003:{id:2003,partType:2,name:'斗战神'}};
    Object.assign(data,{PetCfg:{getById:id=>({name:{410:'缝影娘',407:'更鬼',408:'山花鬼'}[id]})},
      PetSamsaraCfg:{getById:id=>id>0?{id}:null},FashionCfg:{list:Object.values(fashion),getById:id=>fashion[id]}});
    args.loadout={eye:410,links:[407,null,null],sanshi:0,zijin:true};
    let m=(await call('prepare')).message;
    assert.match(m,/未拥有紫金翎/);
    g.ROLE.fashion.level.set(1003,4);
    // 不能打时不换装；能打且只差紫金翎才返回要穿的部件，穿上后再准备。
    entry.view.button_fight=null;
    const closed=await call('prepare').catch(e=>e);
    assert.ok(!closed.wear,'进不了场不换装');
    entry.view.button_fight={};
    const need=await call('prepare');
    assert.equal(JSON.stringify(need),'{"wear":{"id":1003,"from":1002}}');
    assert.deepEqual(actions,[]);
    const wear=extra=>api.dispatch('routine_boss_wear',{role:'42',day:args.day,...extra});
    assert.equal((await wear({id:1003})).done,true);
    assert.equal((await wear({id:1003})).done,true);
    assert.deepEqual(actions.splice(0),['wear1003'],'已穿着不再点');
    assert.ok((await call('prepare')).ready);
    assert.equal((await wear({id:1002,expect:1003})).name,'恶鬼夜叉');
    assert.equal((await wear({id:1003,expect:1005})).changed,true,'玩家自己换过就不动');
    assert.deepEqual(actions.splice(0),['wear1002']);
    await assert.rejects(wear({id:1003,role:'43'}));
    g.ROLE.fashion.onUse.set(1,1003);
    args.loadout={...args.loadout,eye:407,sanshi:1,links:[408]};
    m=(await call('prepare')).message;
    assert.match(m,/阵眼应为更鬼，当前缝影娘/);
    assert.match(m,/连携1应为山花鬼，当前更鬼/);
    assert.match(m,/三尸应为方案2，当前方案1/);
    const seen=await api.dispatch('routine_boss_loadout',{loadouts:{42:{eye:410,temper:1}}});
    assert.equal(seen.current.eye.stage,6);
    assert.equal(JSON.stringify(seen.current.links.map(p=>p.name)),'["更鬼","山花鬼"]');
    assert.equal(seen.current.zijin,true);
    assert.equal(JSON.stringify(seen.options.tempers.map(x=>x.name)),'["方案1","贪财"]');
    assert.equal(JSON.stringify(seen.problems),'["法器淬炼应为方案1，当前贪财"]');
    args.loadout={eye:410,links:[407,408],sanshi:0,artifact:5,temper:2,artifact_desire:1,zijin:true};
    assert.deepEqual(actions,[]);
  }
  if(kind==='dragon'){
    // 不能打时说清原因，而且不进战场。
    const why=async()=>{const r=await call('prepare');assert.ok(!r.ready);assert.deepEqual(actions,[]);return r.message;};
    theater.stage=6;assert.match(await why(),/未到开放时间（酆都战场周日/);
    theater.stage=9;assert.match(await why(),/结算中/);
    theater.stage=0;assert.match(await why(),/未到开放时间/);
    theater.stage=8;theater.myBfId='';assert.match(await why(),/未参加本周酆都战场/);
    theater.myBfId='bf';theater.isUnlock=()=>false;assert.match(await why(),/未加入阴司/);
    theater.isUnlock=()=>true;theater.myBfInfo=null;assert.match(await why(),/次数未知/);
    theater.myBfInfo={bossBattleCnt:3};assert.equal(await why(),'今日挑战次数已用完');
    theater.myBfInfo={bossBattleCnt:0};theater.theaterCfg.monster=4;assert.match(await why(),/不是真龙/);
    theater.theaterCfg.monster=5;
    assert.equal(theater.joins,0);
    // 概要是旧的：进战场才发现打满，退出后给出准确原因。
    state.dayBattleNum=3;assert.equal(await why(),'今日挑战次数已用完');
    assert.ok(theater.joins===1 && !pages.scene && !pages.dragon);
    state.dayBattleNum=0;theater.joined=null;
    const boss=lines.get(5);lines.delete(5);assert.match(await why(),/没有找到真龙/);lines.set(5,boss);
    assert.ok(!pages.scene);
    entry.view.button_fight=null;await why();
    assert.ok(!pages.scene && !pages.dragon);
    entry.view.button_fight={};
    // 准备好后取消，或进场前次数变了：都不点挑战，并退出战场。
    assert.ok((await call('prepare')).ready);
    assert.ok(pages.scene && pages.dragon);
    assert.equal((await call('stop')).state,'stopped');
    assert.ok(!pages.scene && !pages.dragon);
    assert.ok((await call('prepare')).ready);
    theater.joined={bossBattleCnt:1};
    await assert.rejects(call('start'),/进场前状态变化/);
    assert.ok(!pages.scene && !pages.dragon);
    assert.deepEqual(actions,[]);
  }
  assert.ok((await call('prepare')).ready);
  if(kind==='ship'){
    skill.equipPlanId=3;
    await assert.rejects(call('start'));
    assert.deepEqual(actions,[]);
    skill.equipPlanId=2;
    g.ROLE.fashion.onUse.set(1,2003);
    await assert.rejects(call('start'),/进场前状态变化/);
    assert.deepEqual(actions,[]);
    g.ROLE.fashion.onUse.set(1,1003);
  }
  assert.equal((await call('start')).state,'running');
  await assert.rejects(call('start'));
  // 进场时关掉游戏自带的自动用牌，只通知本场，不调用会保存设置的 refreshAuto。
  const autos=[];
  Object.assign(comp,{inAuto:true,autoUseTypes:[2],autoUseQuality:[1,2],autoUseArtifact:true,
    node_ziDong:{active:true},node_shouDong:{active:false},refreshAuto:()=>assert.fail('不能改玩家保存的设置')});
  world.battleSignal.autoUseSettingsChangedSignal={dispatch:(...a)=>autos.push(a)};
  tick();
  assert.equal(JSON.stringify(autos),'[[[2],[1,2],false,true]]');
  assert.deepEqual([comp.inAuto,comp.node_ziDong.active,comp.node_shouDong.active],[false,false,true]);
  assert.deepEqual(actions,['fight',111100,'refresh111100'],source);
  if(kind==='dragon'){
    // 阴司典籍开局自动放的 1 阶十绝不算自己放的，不影响次数和万尸瀑对齐。
    world.battleTime.battleTime=2;
    world.battleSignal.battleUseSkill.fn(0,111100,{},{},false,111100,0);
    world.battleTime.battleTime=1;
  }
  const polled=await call('poll');
  assert.equal(polled.books,1);
  assert.equal(polled.trace.filter(x=>x.kind==='auto_book').length,kind==='dragon'?1:0);
  assert.notEqual(system.onTick,originalTick);
  const logic=comp.cardLogic;
  logic.cardList=comp.cardList.map(item=>item.cardData);
  logic.specialCardList[0].cd=25;
  logic.specialCardList.push({cardId:111500,cardLevel:8});
  logic.cardDrawRuntime={forceCardId:[21200]};
  world.battleTime.battleTime=4;
  tick();
  world.battleSignal.cardAddSync.fn(0,{cardId:21200,uid:90},2);
  assert.equal(actions.filter(id=>id===111500).length,1);
  world.battleTime.battleTime=13.96875;
  system.onTick(1/32);
  assert.equal(actions.filter(id=>id===111500).length,1);
  if(kind==='ship')logic.specialCardList[1].cd=0.2;
  world.battleTime.battleTime=14;
  system.onTick(1/32);
  if(kind==='ship'){
    logic.specialCardList[1].cd=0;
    world.battleTime.battleTime=14.3;tick();
    assert.equal(actions.filter(id=>id===111500).length,1,'错过十秒不追放');
    world.battleTime.battleTime=34;system.onTick(1/32);
  }
  assert.equal(actions.filter(id=>id===111500).length,2);
  logic.specialCardList.pop();logic.specialCardList[0].cd=0;
  pages.result=result;
  tick();
  const done=await call('poll');
  assert.equal(done.state,'done');
  assert.equal(done.pools[1]-done.pools[0],kind==='ship'?30:10);
  assert.equal(done.trace.find(x=>x.kind==='second_pool').error,0);
  assert.equal(done.accuracy[0].hits,1);
  assert.equal(done.accuracy.length,4);
  assert.equal(done.accuracy[3].n,0,'未抽到第四张不能计为失误');
  assert.equal(system.onTick,originalTick);
  assert.equal(world.battleSignal.cardAddSync.fn,null);
  assert.equal(actions.at(-1),'back');
  assert.ok(!pages.scene && !pages.dragon || kind!=='dragon','结算后要退出重新打开的战场');
  state.dayBattleNum=1;g.ROLE.legionShipping.times=1;
  entry.view.node_red.active=false;
  // 三个首领都按最好成绩记分：免费次数打满，第二次照样能进。
  const again=await call('prepare');
  assert.equal(again.ready,true,kind);assert.equal(again.attempt,2,kind);
  if(kind==='dragon')await call('stop');
  state.dayBattleNum=3;g.ROLE.legionShipping.times=3;
  assert.equal((await call('prepare')).message,'今日挑战次数已用完');
  args.manual=true;
  await assert.rejects(call('prepare'));
  await assert.rejects(call('start'));
  // 本地世界由独立的演练入口创建，所有正式按钮和玩法模块都不可用。
  const clicks=actions.filter(x=>x==='fight').length;
  const signal=()=>({on(fn){this.fn=fn;},off(){this.fn=null;}});
  const sim={...world,battleSignal:{...signals,battleReadySignal:signal(),battleQuitSignal:signal(),
      battleResultSignal:signal(),battleUseSkill:signal()},addLoaderDefer(){},
      startBattle(){this.started=true},quitBattle(){this.closed=true}};
  const table={getById:id=>({id,monster:[monster]})};
  const factory={inBattle:()=>false,createBattle(t,options){
    assert.equal(t,type);sim.options=options;return sim;
  }};
  const original=g.System.import;
  const nodeFactory=async()=>({getComponent:()=>({init:async()=>{}})});
  const defs={BattleData:class{setValue(raw){Object.assign(this,raw)}}};
  Object.assign(data,{LegionShippingBossCfg:table,WorldBossPointCfg:table,CommonBossCfg:table});
  g.System.import=async name=>({...await original(name),BattleManager:{ins:factory},
    resolveUIBaseBackRef:()=>()=>{},Defer:class{resolve(){sim.battleSignal.battleReadySignal.fn()}},
    viewHelper:{createLegionShipBattleWorld:nodeFactory,createBattleWorld:nodeFactory,battlePosToGlobal:(_,p)=>p}});
  h.configuration=()=>({cfg,cc,data,defs});
  h.click=()=>assert.fail('演练不能点击正式按钮');
  ui.close=k=>delete pages[k];ui.open=k=>{pages[k]={}};
  ui.openAwaitLoad=async(k,w)=>{assert.equal(k,'battle');pages[k]={battleWorld:w,view:{cardComp:comp}}};
  const local=make(g,h,{mod,bound:()=>assert.fail(),active:x=>!!x,base:{configs:data,clock:{serverTime:Date.UTC(2026,11,20)}}});
  args.snapshot={leftTeam:{roleId:42,team:new Map([[0,{equipSkills:new Map([[111100,8]])}]])}};
  const train=op=>local.dispatch('routine_boss_'+op,args);
  const launched=await train('train');
  assert.equal(launched.state,'running',launched.message);
  assert.equal(sim.started,true);
  tick();
  sim.battleSignal.battleResultSignal.fn();
  assert.equal((await train('poll')).state,'done');
  assert.equal(sim.closed,true);
  assert.ok(pages.home);
  assert.equal(actions.filter(x=>x==='fight').length,clicks);
  assert.equal(g.ROLE.legionShipping.times,3);
  args.snapshot=null;
  assert.equal((await train('train')).state,'failed');
}
(async()=>{
  await run('ship',12,'货舫',101,4006);
  await run('spider',4,'山蜘蛛',2,4002);
  await run('dragon',17,'真龙',101,4005);
  console.log('通过：三种首领、酆都战场进出与提示、橙符、结算、日常防重、次数耗尽时仍可本地演练');
})().catch(e=>{console.error(e);process.exitCode=1});

