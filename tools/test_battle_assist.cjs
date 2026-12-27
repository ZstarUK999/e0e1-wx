const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=(['pve-integration','per-hero','lantern-pet','lantern-pet-release'].includes(process.env.BATTLE_ASSIST_CASE)?fs.readFileSync(path.join(__dirname,'../package/plugin_manager/pve_assist_overlay.js'),'utf8')+'\n':'')+fs.readFileSync(process.env.BATTLE_ASSIST_SOURCE || path.join(__dirname,'../package/plugin_manager/battle_assist_runtime.js'),'utf8');
class Signal {
  constructor(){this.listeners=[];}
  on(f,c){this.listeners.push([f,c]);}
  off(f,c){this.listeners=this.listeners.filter(x=>x[0]!==f || x[1]!==c);}
  emit(...args){for(const [f,c] of [...this.listeners])f.apply(c,args);}
  dispatch(...args){this.emit(...args);}
}
async function setup({cd=0,period=20,positionless=false,overlay=false,awakened=false,fixtureCase=null,fixture=null,lanternTest=false,perHero=false,battleType=null}={}) {
  let energy=true,interval=null,worlds=[],casts=[],countdowns=[],spawned=[],diagnostics=[];
  const id=fixtureCase?fixtureCase.book:positionless?111200:110300;
  const rootSkill=fixtureCase?fixtureCase.root:awakened?111220:id;
  const cfg={SkillBookCfg:{getById:k=>({id:k,skill:[k],cdProperties1:[period]})},
    SkillCfg:{getById:k=>awakened && k===111220?{id:k,bookId:id,_properties:[{name:'sumSkill',expression:'111230'}],properties:[{name:'sumSkill',expr:{parsed:true}}]}:
      k===id?{id:k,bookId:id,_properties:[{name:'sumSkill',expression:String(id+10)}]}:
      ({id:k,bookId:0,_active:[k],properties:[],cd:k===111230?12:period})},
    ActiveSkillCfg:{getById:k=>({id:k,_emitters:[k]})},EmitterCfg:{getById:k=>({id:k,bulletIds:[k]})},
    BulletCfg:{getById:k=>({id:k,behavior:4,behaviorParams:['0.5','8'],lifeTime:4,_effects:[]})},
    BuffCfg:{getById:()=>null},BuffTag:{FROZEN:1,STUN:2},BulletBehaviorType:{INTERVAL:4}};
  if(fixture){
    for(const [table,rows] of Object.entries(fixture.tables)){
      const byId=new Map(rows.map(r=>[r.id,r]));cfg[table]={getById:k=>byId.get(k)};
    }
    cfg.BuffTag=fixture.BuffTag;cfg.BulletBehaviorType=fixture.BulletBehaviorType;
  }
  class Node {
    static EventType={TOUCH_START:'start',TOUCH_MOVE:'move',TOUCH_END:'end',TOUCH_CANCEL:'cancel'};
    constructor(name){this.name=name;this.children=[];this.handlers={};this.isValid=true;}
    addChild(n){n.parent=this;this.children.push(n);}
    addComponent(T){
      if(T===Graphics || T===Label){assert(!this.renderer,'Only one UIRenderer is allowed per Cocos node');this.renderer=T;}
      const component=new T();component.node=this;return this[T.name]=component;
    }
    getComponent(C){return this[C.name];}
    on(k,f){this.handlers[k]=f;}
    setPosition(){}
    destroy(){this.isValid=false;}
  }
  class UITransform {setContentSize(){}}
  class Graphics {constructor(){this.fills=[];this.strokes=0;}clear(){this.fills=[];this.strokes=0;}roundRect(){}rect(){}circle(){}moveTo(){}lineTo(){}fill(){this.fills.push(this.fillColor);}stroke(){this.strokes++;}}
  class Label {static Overflow={CLAMP:1};}
  const host=new Node('host'),cc={Node,UITransform,Graphics,Label,HorizontalTextAlignment:{CENTER:1},Color:class {constructor(...values){this.values=values;}},BlockInputEvents:class {},view:{getVisibleSize:()=>({width:1000,height:1000})}};
  const logic={checkSpecialCardEnergy:()=>energy,specialCardList:[{cardId:id,cd:0},{cardId:111100,cd:0}],useSpecialCardNum:0,
    onTick(dt){for(const c of this.specialCardList)c.cd=Math.max(0,c.cd-dt);},
    canUseSpecialCard(k){return energy && this.specialCardList.find(c=>c.cardId===k).cd<=0;}};
  const localHeroIndex=perHero?1:undefined;
  const otherLogic={...logic,heroIndex:0,specialCardList:logic.specialCardList.map(card=>({...card}))};
  if(perHero)logic.heroIndex=localHeroIndex;
  const system=perHero?{cardLogics:[otherLogic,logic],onTick(dt){for(const l of this.cardLogics)l.onTick(dt);}}:logic;
  const nativeTick=system.onTick;
  const world={options:{battleData:{id:'test',type:battleType ?? (perHero?27:lanternTest?10:1)},localHeroIndex},battleState:{curState:1},battleTime:{battleTime:0,isSkipping:false,timeScale:1},
    systemManager:{getSystem:()=>system},battleSignal:{useSkill:new Signal(),battleUseSkill:new Signal(),playerAutoUseCard:new Signal(),
      ...(battleType===6?{showBossWaitDieLine:new Signal(),phaseMaxWave:new Signal(),cutBossLine:new Signal(),battleQuitSignal:new Signal()}:{})},getFightHero:()=>({})};
  // Battle work and card UI are independent subscribers in the real client.
  const skillArgs=(...args)=>perHero?args.slice(1):args;
  world.battleSignal.battleUseSkill.on((...args)=>{const [skill,,end]=skillArgs(...args);spawned.push({skill,end});});
  world.battleSignal.playerAutoUseCard.on((...args)=>{
    const [book,uid,end]=skillArgs(...args);
    countdowns.push(perHero?{heroIndex:args[0],book,uid,end}:{book,uid,end});
  });
  world.battleSignal.useSkill.on((...args)=>{
    const [skill,start,end,manual,key]=skillArgs(...args),heroIndex=perHero?args[0]:undefined;
    const target=perHero?system.cardLogics.find(card=>card.heroIndex===heroIndex):logic;
    if(!target || !target.canUseSpecialCard(key))return;
    target.specialCardList.find(c=>c.cardId===key).cd=cd;target.useSpecialCardNum++;
    casts.push({key,skill,start,time:world.battleTime.battleTime,end,manual,...(perHero?{heroIndex}:{})});
    world.battleSignal.battleUseSkill.emit(...args);
  });
  worlds=[world];
  const helper={isFrameSyncType:k=>k===99,isServerResultPvpType:k=>k===98,
    getLocalHeroIndex:w=>w.options.localHeroIndex,
    battleSkillViewIndicatorFixBattlePos:p=>p,getAllRequireSkillLevels:()=>new Map([[111100,1],[id,fixtureCase?fixtureCase.level:awakened?8:1]]),
    getEvolutionSkillId:k=>fixtureCase && k===id?rootSkill:k===111100?111108:rootSkill};
  const modules={'battle-manager.ts':{BattleManager:{ins:{getBattles:()=>worlds}}},'system-card-logic.ts':{SystemCardLogic:class {}},
    'configs.ts':cfg,'battle-helper.ts':{battleHelper:helper},'types-battle.ts':{BattleState:{Running:1,KO:6}},'vector2.ts':{Vector2:class {constructor(x,y){this.x=x;this.y=y;}}},
    'battle-const.ts':{BattleConst:{HERO_INIT_POS:{clone:()=>({x:0,y:168})}}}};
  if(lanternTest || perHero){modules['comp-battle-context.ts']={CompBattleContext:class{}};modules['ui-subdue-battle.ts']={};}
  const g={console:{info:(tag,value)=>diagnostics.push({tag,...JSON.parse(value)})},System:{import:async name=>name==='cc'?cc:modules[name.split('/').pop()]},UIManager:{ins:{system:host}}};
  let clock=0;
  const ctx={console,Date:{now:()=>clock},setInterval:f=>(interval=f,1),clearInterval:()=>{interval=null;}};
  vm.createContext(ctx);vm.runInContext(source+'\nthis.create=createBattleAssistRuntime;',ctx);
  const api=ctx.create(g,!['lantern-pet-release','ghost-gate-release'].includes(process.env.BATTLE_ASSIST_CASE)),config={enabled:true,shijue:overlay,books:{[id]:{enabled:true,count:5}}};
  await api.configure(config);
  const resources=api.resourceStatus();
  assert.equal(typeof resources.worlds,'number');
  assert.equal(typeof resources.speedWorlds,'number');
  return {api,config,id,logic,world,casts,host,countdowns,spawned,diagnostics,g,cfg,modules,system,nativeTick,
    manual(hero=localHeroIndex){const args=[rootSkill,{x:0,y:0},{x:432,y:10},true,id];world.battleSignal.useSkill.emit(...(perHero?[hero,...args,0]:args));},
    tick(t){const dt=t-world.battleTime.battleTime;world.battleTime.battleTime=t;system.onTick(dt);},
    clock(t){clock=t;},discover(){interval && interval();},energy(v){energy=v;},clearWorlds(){worlds=[];}};
}
(async()=>{
  if(process.env.BATTLE_ASSIST_CASE==='per-hero') {
    const f=await setup({perHero:true});
    assert.equal(f.api.resourceStatus().worlds,1);
    assert.ok(f.api.pveStatus().visibleNodeCount>0,'新版卡牌系统仍挂载悬浮窗');
    f.manual(0);
    assert.equal(f.api.snapshot()[0].chains.length,0,'不接管另一角色的卡牌');
    f.manual();
    const [chain]=f.api.snapshot()[0].chains;
    assert.equal(chain.count,1);
    f.tick(chain.due);
    assert.equal(f.api.snapshot()[0].chains[0].count,2);
    assert.equal(f.casts.at(-1).heroIndex,1);
    assert.equal(f.casts.at(-1).manual,false);
    assert.equal(f.countdowns.length,1);
    const {heroIndex,book,uid,end}=f.countdowns[0];
    assert.deepEqual({heroIndex,book,uid,x:end.x,y:end.y},{heroIndex:1,book:f.id,uid:0,x:432,y:10});
    f.clearWorlds();f.discover();
    assert.equal(f.api.pveStatus().nodeCount,0);
    assert.equal(f.system.onTick,f.nativeTick);
    f.api.destroy();
    console.log('PASS per-hero card binding, overlay, local casts, countdown and cleanup');return;
  }
  if(['lantern-pet','lantern-pet-release'].includes(process.env.BATTLE_ASSIST_CASE)) {
    const f=await setup({lanternTest:true});
    const {world,modules,cfg,g}=f;
    const context={pickupMonsters:[]};world.sceneEntity={getComponent:()=>context};
    world.options.stageConfig={phase:[111,99]}; // configured order, not numeric ID
    class PetSkillButton{}; class CompSkillEnergy{};
    modules['pet-skill-button.ts']={PetSkillButton};modules['comp-hero.ts']={CompSkillEnergy};
    cfg.SkillType={ENERGY:5};cfg.EmitterCfg={getById:id=>id===10006?{prepare:.2}:null};
    let energyReady=true,presses=0;
    const energy={active:false,auto:false,petEnergySkillCastCount:0,checkCanUseEnergy:()=>energyReady};
    // v78 起冷却周期是类的静态方法，鬼仆用的是它的子类；旧版是实例方法。同一套流程两种都要能放。
    class SkillCondCD{static getCooldown(recipe){return recipe.cd;}}
    class SkillCondHoldCd extends SkillCondCD{holdTime=0;}
    const holdCd=process.env.LANTERN_COOLDOWN==='legacy'?{getCooldown:()=>10,holdTime:0}:new SkillCondHoldCd();
    const petSkill={cfg:{bookId:340600},cd:10,cdTimer:10,preCond:{cond:[{check:()=>true},holdCd]}};
    const passive=new Map([[341504,{}]]);
    const pet={compPet:{config:{id:407}},compSkillAssistant:{typeSkills:new Map([[5,[petSkill]]]),allSkills:passive},getComponent:()=>energy};
    world.getFightPet=()=>pet;
    const button={node:{isValid:true,activeInHierarchy:true},battleWorld:world,resolvePetEntity:()=>pet,isInComboFlow:()=>false,
      onSkillButtonClick(){presses++;energy.active=true;}};
    g.UIManager.ins.root={getComponentsInChildren:Type=>Type===PetSkillButton?[button]:[]};
    function lantern(phase,elapsed,executing=true){
      const action={emitterId:10006,startTime:2,time:elapsed,isStart:false};
      const context={shareData:{skillEmitted:false},activeSkillEntity:{compBehaviors:{behaviors:[]}}};
      context.activeSkillEntity.compBehaviors.behaviors.push({skillContext:context,timeLine:{actions:[action]}});
      const recipe={executing,skillContexts:new Map([[1,context]])};
      return {e:{compMonster:{phase,config:{skill:[10006],name:'精英·提灯人'}},compLife:{current:100},
        compSkillAssistant:{allSkills:new Map([[10006,recipe]])}},recipe,action,context};
    }
    const higher=lantern(99,1.7),lower=lantern(111,1.7,false);
    context.pickupMonsters=[higher.e,lower.e];
    const enable=(on,lead=.5)=>f.api.configure({...f.config,zhongkui:{enabled:true,lantern_auto_pet:on,lantern_pet_lead:lead}});
    if(process.env.BATTLE_ASSIST_CASE==='lantern-pet-release'){
      lower.e.compBuffTags={isStun:true};
      const gameImport=g.System.import;
      g.System.import=async name=>{
        assert(!name.endsWith('pet-skill-button.ts'),'release must not load the auto release feature');
        return await gameImport(name);
      };
      await enable(true);f.tick(.05);assert.equal(presses,0,'saved development settings cannot activate release build');
      f.api.destroy();console.log('PASS release build ignores enabled auto-pet settings');return;
    }
    await enable(false);f.tick(.05);assert.equal(presses,0);
    await enable(true);f.tick(.1);assert.equal(presses,0,'must wait for the lowest uncontrolled wave');
    lower.e.compBuffTags={isStun:true};higher.action.time=1.6;f.tick(.15);assert.equal(presses,0,'.6 seconds until emission is too early');
    higher.action.time=1.7;energyReady=false;f.tick(.2);assert.equal(presses,0,'insufficient energy');energyReady=true;
    passive.clear();f.tick(.25);assert.equal(presses,0,'no Wanxiang anti-heal');passive.set(341504,{});
    petSkill.cdTimer=9.9;f.tick(.3);assert.equal(presses,0,'native CD');petSkill.cdTimer=10;
    holdCd.holdTime=1;f.tick(.32);assert.equal(presses,0,'linked skill hold');holdCd.holdTime=0;
    higher.context.shareData.skillEmitted=true;f.tick(.35);assert.equal(presses,0,'shot already emitted');higher.context.shareData.skillEmitted=false;
    g.UIManager.ins.popup={children:[{active:true}]};f.tick(.4);assert.equal(presses,0,'no action over modal');g.UIManager.ins.popup.children=[];
    f.tick(.45);assert.equal(presses,1);assert.equal(higher.action.time,1.7);assert.equal(f.diagnostics.at(-1).lanternPet.lead,.5);
    energy.active=false;energy.petEnergySkillCastCount++;f.tick(.5);f.tick(.55);assert.equal(presses,1,'no repeat for same emitter action');
    assert.equal(f.diagnostics.at(-1).lanternPet.status,'已释放');
    const next=lantern(99,1.45);context.pickupMonsters=[next.e];
    await enable(true,.75);f.tick(.6);assert.equal(presses,2,'uses GUI-configured lead');
    assert.equal(f.diagnostics.at(-1).lanternPet.lead,.75);
    f.api.destroy();console.log('PASS configured pre-projectile timing, lowest-wave targeting, native energy/CD/anti-heal checks, one input per shot');return;
  }
  if(['ghost-gate','ghost-gate-release'].includes(process.env.BATTLE_ASSIST_CASE)) {
    const release=process.env.BATTLE_ASSIST_CASE==='ghost-gate-release';
    const setupGate=async()=>{
      const f=await setup({battleType:6});
      const {world}=f,events=[];
      world.options.stageConfig={phase:[601,602,603]};
      const stats=new Map();world.statistics={get:(k,d)=>stats.has(k)?stats.get(k):d};
      world.pause=()=>events.push('pause');world.resume=()=>events.push('resume');
      world.battleSignal.cutBossLine.on(e=>events.push('cut:'+e.compMonster.config.name));
      world.battleSignal.battleQuitSignal.on(w=>{events.push('quit');assert.equal(w,world);});
      return {...f,events,stats};
    };
    if(release){
      // 发行版：即使配置里开着也不生效
      const f=await setupGate();
      const api=f.api;
      await api.configure({...f.config,ghost_gate_finish:true});
      f.world.battleSignal.showBossWaitDieLine.emit({compMonster:{config:{name:'饕餮'}}},{x:0,y:0});
      f.tick(1);f.world.battleSignal.phaseMaxWave.emit(603);f.tick(2);
      assert.deepEqual(f.events,[]);api.destroy();
      console.log('PASS release build ignores ghost gate auto cut/quit');return;
    }
    let f=await setupGate();
    // 未开启开关：不斩杀
    f.world.battleSignal.showBossWaitDieLine.emit({compMonster:{config:{name:'饕餮'}}},{x:0,y:0});
    f.tick(1);assert.deepEqual(f.events,[]);f.api.destroy();

    f=await setupGate();
    await f.api.configure({...f.config,ghost_gate_finish:true});
    const boss={compMonster:{config:{name:'饕餮'}}};
    f.tick(.5);assert.deepEqual(f.events,[],'斩杀线出现前什么都不做');
    f.world.battleSignal.phaseMaxWave.emit(601);
    f.world.battleSignal.showBossWaitDieLine.emit(boss,{x:0,y:0});
    assert.deepEqual(f.events,[],'信号回调内不直接斩杀，下一帧处理');
    f.tick(1);assert.deepEqual(f.events,['cut:饕餮']);
    assert.equal(f.api.snapshot()[0].ghostGate.status,'已斩杀，等待最后一波结算');
    f.world.battleSignal.showBossWaitDieLine.emit(boss,{x:0,y:0});f.tick(1.1);
    assert.deepEqual(f.events,['cut:饕餮'],'同一场只斩杀一次');
    f.world.battleSignal.phaseMaxWave.emit(602);f.tick(1.2);
    assert.deepEqual(f.events,['cut:饕餮'],'最后一波未计入前不退出');
    f.world.battleSignal.phaseMaxWave.emit(603);f.tick(1.3);
    assert.deepEqual(f.events,['cut:饕餮','pause','resume','quit']);
    assert.equal(f.api.snapshot()[0].ghostGate.status,'已退出');
    f.tick(1.4);assert.equal(f.events.filter(e=>e==='quit').length,1,'只退出一次');
    f.api.destroy();

    // 已 KO（胜利结算中）：与原生暂停按钮一样恢复而不退出
    f=await setupGate();
    await f.api.configure({...f.config,ghost_gate_finish:true});
    f.world.battleSignal.showBossWaitDieLine.emit(boss,{x:0,y:0});f.tick(1);
    f.stats.set('MaxWave',603);
    f.world.pause=()=>{f.events.push('pause');f.world.battleState.curState=6;};
    f.tick(1.1);
    assert.deepEqual(f.events,['cut:饕餮','pause','resume']);
    assert.equal(f.api.snapshot()[0].ghostGate.status,'已胜利结算，无需退出');
    f.api.destroy();

    // 非鬼门关战斗不接管
    const other=await setup();
    await other.api.configure({...other.config,ghost_gate_finish:true});
    assert.equal(other.api.snapshot()[0].ghostGate,null);other.api.destroy();
    console.log('PASS ghost gate: wait-die line → native cut signal next frame, quit only after last wave counted, KO guard, once per battle');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='diagnostics') {
    const x=await setup({overlay:true});
    assert.deepEqual(x.diagnostics.map(d=>d.stage),['battle-bound','overlay-before-first-render','overlay-after-first-render','heartbeat']);
    const n=x.diagnostics.length;for(let i=0;i<20;i++)x.discover();assert.equal(x.diagnostics.length,n);
    x.clock(5000);x.tick(13);x.discover();assert.equal(x.diagnostics.at(-1).stage,'heartbeat');assert.equal(x.diagnostics.at(-1).time,13);
    x.world.battleSignal.useSkill.emit(111108,{x:0,y:0},{x:100,y:0},true,111100);
    assert.equal(x.diagnostics.at(-1).stage,'shijue-success');assert.equal(x.diagnostics.at(-1).shijue.first,13);
    x.clearWorlds();x.discover();assert.equal(x.diagnostics.at(-1).stage,'battle-unbind');x.api.destroy();
    console.log('PASS durable diagnostic breadcrumbs, first-render boundaries, 5s throttle, casts and cleanup');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='shijue-phase') {
    let x=await setup({overlay:true,cd:45});
    await x.api.configure({...x.config,shijue_settings:{count:0,interval:20}});
    const toggle=()=>{const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');panel.handlers.start();panel.handlers.end({});};
    toggle();x.tick(1);assert.equal(x.casts.length,1,'first release establishes a nonzero anchor immediately');
    assert.equal(x.api.snapshot()[0].shijueFirst,1);
    x.tick(21);x.tick(41);x.tick(46);assert.equal(x.casts.length,1,'CD readiness between anchored rounds must not cast');
    x.energy(false);x.tick(61);x.energy(true);x.tick(62);assert.equal(x.casts.length,1,'energy recovery must not fill a missed round');
    x.tick(81);assert.deepEqual(x.casts.map(c=>c.time),[1,81]);
    assert.equal(x.api.snapshot()[0].shijueFirst,1);x.api.destroy();
    x=await setup({overlay:true,cd:10});
    await x.api.configure({...x.config,shijue_settings:{count:0,interval:20}});
    x.tick(3);x.world.battleSignal.useSkill.emit(111108,{x:0,y:0},{x:100,y:0},true,111100);toggle();
    x.tick(13);x.tick(20);assert.equal(x.casts.length,1);x.tick(23);assert.equal(x.casts.length,2,'manual first release anchors rounds at 23,43,63');
    x.tick(34);x.world.battleSignal.useSkill.emit(111108,{x:0,y:0},{x:100,y:0},true,111100);
    assert.equal(x.api.snapshot()[0].shijueFirst,3,'later manual release preserves first anchor');
    x.tick(43);x.tick(54);assert.equal(x.casts.length,3,'manual cooldown skips 43 and must not move the grid to 54');
    x.tick(63);assert.equal(x.casts.length,4);
    x.tick(90);assert.equal(x.casts.length,4,'late callbacks skip missed grid nodes');
    x.tick(103.03);assert.equal(x.casts.length,5,'fixed tick rounding remains valid');
    assert.equal(x.api.snapshot()[0].shijueDue,123);
    toggle();toggle();x.tick(113.03);assert.equal(x.casts.length,5);
    x.energy(false);x.tick(123);x.energy(true);x.tick(124);assert.equal(x.casts.length,5);x.tick(143);assert.equal(x.casts.length,6);
    assert.equal(x.api.snapshot()[0].shijueFirst,3);
    x.api.destroy();console.log('PASS first-success anchored rounds, energy/CD skips, manual casts, toggle, missed rounds and fixed-tick rounding');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='shijue-interval-baseline') {
    const x=await setup({overlay:true,cd:10});
    await x.api.configure({...x.config,shijue_settings:{count:0,interval:20}});
    const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');
    const toggle=()=>{panel.handlers.start();panel.handlers.end({});};
    // The player casts first, then enables the helper. Native cooldown is 10s.
    x.world.battleSignal.useSkill.emit(111108,{x:0,y:0},{x:100,y:0},true,111100);
    assert.equal(x.api.snapshot()[0].shijueLast,0);toggle();
    x.tick(10);assert.equal(x.casts.length,1,'CD ready must not bypass 20-second interval after manual cast');
    x.tick(19.99);assert.equal(x.casts.length,1);x.tick(20);assert.equal(x.casts.length,2);
    assert.equal(x.api.snapshot()[0].shijueCount,1,'success event must not double-count helper casts');
    x.tick(30);assert.equal(x.casts.length,2);x.tick(40);assert.equal(x.casts.length,3);
    // Reopening the switch resets batch count, not the last successful cast.
    toggle();toggle();x.tick(50);assert.equal(x.casts.length,3);
    x.tick(60);assert.equal(x.casts.length,4);assert.equal(x.api.snapshot()[0].shijueCount,1);
    await x.api.configure({...x.config,shijue_settings:{count:0,interval:0}});
    x.tick(70);assert.equal(x.casts.length,5,'zero interval still follows native CD');
    x.api.destroy();console.log('PASS 20s interval with 10s CD, manual baseline, preserved baseline after toggling, count and zero interval');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='shijue-wanshi-sync') {
    const wanshi={book:111500,root:111500,level:1};
    const start=async(settings,cd=45,fixtureCase=wanshi)=>{
      const x=await setup({overlay:true,cd,fixtureCase});
      await x.api.configure({...x.config,books:{},shijue_wanshi_sync:true,shijue_settings:settings});
      const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');
      x.toggle=()=>{panel.handlers.start();panel.handlers.end({});};
      x.run=(from,to)=>{for(let i=Math.round(from*32);i<=Math.round(to*32);i++)x.tick(i/32);};
      x.ten=()=>x.casts.filter(c=>c.key===111100).map(c=>c.time);
      return x;
    };
    const near=(actual,expected)=>{assert.equal(actual.length,expected.length,JSON.stringify(actual));
      expected.forEach((t,i)=>assert(actual[i]>=t-1e-6 && actual[i]<=t+.07,`${actual[i]} vs ${t}`));};
    // 先等万尸瀑，放出后 0.1 秒跟；45 秒冷却落在两轮之间，等到第 60 秒那轮。
    let x=await start({count:0,interval:0});x.toggle();x.run(0,3);assert.equal(x.ten().length,0);
    x.manual();x.run(3,130);near(x.ten(),[3.1,63.1,123.1]);
    // 冷却刚好等于整轮时，帧取整不能让它漏掉一轮。
    x.api.destroy();x=await start({count:0,interval:0},20);x.toggle();x.manual();x.run(0,85);
    assert.equal(x.ten().length,5);x.ten().forEach((t,i)=>assert(t>=20*i+.1-1e-6 && t<=20*i+.6));
    x.api.destroy();
    // 无冷却也每轮只放一次；第二个潭不改相位；缺能跳过该轮；中途打开开关也对齐。
    x=await start({count:0,interval:0},0);x.manual();x.run(0,5);x.toggle();x.run(5,7);x.manual();x.run(7,22);near(x.ten(),[20.1]);
    x.energy(false);x.run(22,42);x.energy(true);x.run(42,62);near(x.ten(),[20.1,60.1]);x.api.destroy();
    // 刚过卡秒点才点开（20.3 秒）：不立即放，等 40.1 秒。
    x=await start({count:0,interval:0},0);x.manual();x.run(0,20.3);x.toggle();x.run(20.3,41);near(x.ten(),[40.1]);x.api.destroy();
    // 间隔为最短间隔，次数限制照旧。
    x=await start({count:2,interval:40},0);x.toggle();x.manual();x.run(0,130);near(x.ten(),[.1,40.1]);
    assert.equal(x.api.snapshot()[0].shijue,false);x.api.destroy();
    // 没带万尸瀑：按原逻辑立即释放。
    x=await start({count:0,interval:0},45,null);x.toggle();x.tick(1);assert.deepEqual(x.ten(),[1]);x.api.destroy();
    console.log('PASS Shijue follows each Wanshi cycle by 0.1s: waiting, cooldown, energy skip, second pool, interval/count, fallback');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='shijue-settings') {
    const x=await setup({overlay:true});
    await x.api.configure({...x.config,shijue_settings:{count:2,interval:5}});
    const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');
    const toggle=()=>{panel.handlers.start();panel.handlers.end({});};
    toggle();x.tick(5);assert.equal(x.casts.length,1);assert.equal(x.api.snapshot()[0].shijueCount,1);
    x.tick(9.99);assert.equal(x.casts.length,1);
    x.energy(false);x.tick(10);assert.equal(x.casts.length,1);x.energy(true);x.tick(11);assert.equal(x.casts.length,1);x.tick(15);
    assert.equal(x.casts.length,2);assert.equal(x.api.snapshot()[0].shijue,false);
    x.tick(20);assert.equal(x.casts.length,2);toggle();x.tick(25);assert.equal(x.api.snapshot()[0].shijueCount,1);
    x.world.battleState.curState=0;x.tick(40);assert.equal(x.casts.length,3);
    x.world.battleState.curState=1;x.tick(40);assert.equal(x.casts.length,4);
    x.api.destroy();console.log('PASS Shijue count/interval, energy wait, pause, re-enable resets count');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='pve-integration') {
    const x=await setup({overlay:true});
    function find(name,n=x.host){if(!n.isValid)return null;if(n.name===name)return n;for(const c of n.children){const r=find(name,c);if(r)return r;}return null;}
    function click(name){const n=find(name);assert(n && n.active,name);n.handlers.start({});n.handlers.end({});}
    click('pve.tab.chain');x.manual();x.discover();assert(find('pve.contents').Label===undefined);
    assert(find('pve.contents').children[0].Label.string.includes('等待释放'));
    click('pve.shijue');assert(x.api.snapshot()[0].shijue);
    click('pve.collapse');assert(find('pve.ball').active);click('pve.ball');
    x.clearWorlds();x.discover();assert(!find('pve.panel'));x.api.destroy();
    console.log('PASS production factory integration: manual chain -> status, Shijue, ball, battle cleanup');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='wind-phase') {
    const fixture=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/battle_books.json'),'utf8'));
    const c=fixture.cases.find(c=>c.book===111200 && c.root===111220);
    for(const cd of [0,60]) {
      const x=await setup({fixtureCase:c,fixture,cd});
      await x.api.configure({...x.config,books:{[c.book]:{enabled:true,count:3}}});x.manual();
      assert.equal(x.api.snapshot()[0].chains[0].duration,4);
      const second=cd?64:4,third=cd?128:8;
      x.tick(second-0.01);assert.equal(x.casts.length,1);x.tick(second);
      assert.equal(x.casts.length,2);x.tick(third);assert.equal(x.casts.length,3);
      assert.deepEqual(x.casts.map(c=>c.time%12),[0,4,8]);x.api.destroy();
    }
    const bell=fixture.cases.find(c=>c.book===111600 && c.period===20 && c.duration===8);
    assert(bell,'fixture must contain the 20s/8s bell');
    const x=await setup({fixtureCase:bell,fixture});
    await x.api.configure({...x.config,books:{[bell.book]:{enabled:true,count:3}}});x.manual();
    assert.equal(x.api.snapshot()[0].chains[0].due,20/3);
    x.tick(20/3);x.tick(40/3);assert.equal(x.casts.length,3);x.api.destroy();
    console.log('PASS: wind 4s phases, card cooldown, bell 20/3 spacing');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='catalog') {
    const fixture=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/battle_books.json'),'utf8'));
    let controls=0,shijue=0;
    for(const c of fixture.cases){
      const x=await setup({fixtureCase:c,fixture,overlay:c.book===111100});
      try{
        if(c.book===111100){
          const p=x.host.children.find(n=>n.name==='e0e1_battle_assist');p.handlers.start();p.handlers.end({});x.tick(1);
          assert.equal(x.casts[0].skill,c.root);shijue++;continue;
        }
        x.manual();const s=x.api.snapshot()[0].chains[0];
        assert.equal(s.active,true,JSON.stringify(c));assert.equal(s.period,c.period,JSON.stringify(c));
        assert.equal(s.duration,c.duration,JSON.stringify(c));assert.equal(s.due,Math.min(c.duration,c.period/5),JSON.stringify(c));
        x.tick(s.due);assert.equal(x.casts[1].skill,c.root,JSON.stringify(c));assert.equal(x.countdowns.length,1);controls++;
        const a=await setup({fixtureCase:c,fixture});
        try {
          await a.api.configure({...a.config,books:{[c.book]:{enabled:true,count:0}}});a.manual();
          const state=a.api.snapshot()[0].chains[0],expected=Math.ceil(c.period/c.duration);
          assert.equal(state.target,expected,JSON.stringify(c));assert.equal(state.active,expected>1);
        } finally {a.api.destroy();}
      }finally{x.api.destroy();}
    }
    assert.equal(controls,169);assert.equal(shijue,21);
    console.log(`PASS: all ${fixture.catalog.length} books, ${controls} chain variants, ${shijue} Shijue variants`);return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='awakened-wind') {
    const x=await setup({positionless:true,awakened:true,period:20});x.manual();
    assert.equal(x.api.snapshot()[0].chains[0].active,true,'awakened wind must be armed');
    assert.equal(x.api.snapshot()[0].chains[0].due,2.4,'use actual awakened attack cooldown, not the base-book list');
    x.tick(12);assert.equal(x.casts.length,2);assert.equal(x.casts[1].skill,111220);
    assert.equal(x.countdowns.length,1);x.api.destroy();console.log('PASS: awakened wind 111220 -> 111230, 12s');return;
  }
  if(process.env.BATTLE_ASSIST_CASE==='overlay') {
    const x=await setup({overlay:true});
    const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');
    const text=panel.children.find(n=>n.name==='十绝阵开关文字');
    assert(text && text.Label.string.includes('十绝阵：关闭'));
    assert.equal(panel.renderer.name,'Graphics');assert.equal(text.renderer.name,'Label');
    assert.equal(panel.Graphics.strokes,1,'button must have a visible border');
    const closed=panel.Graphics.fills.at(-1).values;
    const outside={getUILocation:()=>({x:500,y:500})};
    panel.handlers.start(outside);panel.handlers.end(outside);
    assert.equal(x.api.snapshot()[0].shijue,false,'clicking outside the button must not toggle');
    panel.handlers.start({});const pressed=panel.Graphics.fills.at(-1).values;
    assert.notDeepEqual(pressed,closed,'press must darken the button');
    panel.handlers.cancel();assert.deepEqual(panel.Graphics.fills.at(-1).values,closed);
    panel.handlers.start({});panel.handlers.end({});
    assert(text.Label.string.includes('点击关闭'));
    assert.notDeepEqual(panel.Graphics.fills.at(-1).values,closed,'enabled button must use a different color');
    x.api.destroy();console.log('PASS: separate Cocos renderers and visible switch text');return;
  }
  {
    const x=await setup();
    const preview=x.api.timingPreview().find(r=>r.id===x.id);
    assert.equal(preview.automatic,4);assert.equal(preview.level,1);
    await x.api.configure({...x.config,books:{[x.id]:{enabled:true,count:3,interval:2.5}}});
    assert.equal(x.api.timingPreview().find(r=>r.id===x.id).interval,2.5);
    x.manual();x.tick(2.5);x.tick(5);assert.deepEqual(x.casts.map(c=>c.time),[0,2.5,5]);x.api.destroy();
    const y=await setup({cd:60});
    await y.api.configure({...y.config,books:{[y.id]:{enabled:true,count:3,interval:2.5}}});
    y.manual();y.tick(60);assert.equal(y.casts.length,1);y.tick(62.5);assert.equal(y.casts.length,2);y.api.destroy();
    const z=await setup();z.manual();z.tick(1);
    await z.api.configure({...z.config,books:{[z.id]:{enabled:true,count:5,interval:3}}});
    z.tick(1);assert.equal(z.api.snapshot()[0].chains[0].due,3);z.tick(3);assert.equal(z.casts.length,2);z.api.destroy();
  }
  {
    const x=await setup();
    const text=()=>x.host.children.filter(n=>n.isValid && n.name==='e0e1_battle_assist').at(-1)?.children[0].Label.string;
    x.manual();assert(text().includes('等待4.0秒释放'));
    x.tick(1);x.discover();assert(text().includes('等待3.0秒释放'));
    x.energy(false);x.tick(4);x.discover();assert(text().includes('能量不足，等待能量'));
    x.energy(true);x.tick(5);x.manual();x.discover();assert(text().includes('玩家手动释放'));
    assert(text().includes('5秒'));x.clock(4001);x.discover();assert(text().includes('1秒'));
    x.clock(5001);x.discover();assert.equal(text(),undefined);x.api.destroy();
    const y=await setup();
    await y.api.configure({...y.config,books:{[y.id]:{enabled:true,count:2}}});
    y.manual();y.tick(4);y.discover();
    const p=y.host.children.find(n=>n.isValid && n.name==='e0e1_battle_assist');
    assert(p.children[0].Label.string.includes('控制链已完成'));
    y.clock(5000);y.discover();assert.equal(p.isValid,false);y.api.destroy();
  }
  let x=await setup();x.manual();
  for(const t of [4,8,12,16,20,24])x.tick(t);
  assert.deepEqual(x.casts.map(c=>c.time),[0,4,8,12,16]);
  assert.equal(x.spawned.length,5,'all five placements must reach battleUseSkill');
  assert.equal(x.countdowns.length,4,'four assisted casts must update the official top countdown');
  assert(x.countdowns.every(c=>c.book===110300 && c.end.x===432 && c.end.y===10));
  assert(x.casts.slice(1).every(c=>c.start.x===0 && c.start.y===168),'assisted casts must use the official hero origin');
  assert(x.casts.every(c=>c.end.x===432 && c.end.y===10));
  assert.equal(x.api.snapshot()[0].chains[0].active,false);x.api.destroy();

  x=await setup({cd:60});x.manual();x.tick(60);assert.equal(x.casts.length,1);
  x.tick(64);assert.equal(x.casts.length,2);assert.equal(x.api.snapshot()[0].chains[0].due,128);x.api.destroy();

  x=await setup();x.manual();x.tick(1);x.manual();x.tick(30);
  assert.equal(x.casts.length,2);assert.equal(x.api.snapshot()[0].chains[0].active,false);x.api.destroy();

  x=await setup();x.world.battleSignal.useSkill.emit(x.id,{x:0,y:0},{x:1,y:0},false,x.id);
  assert.equal(x.api.snapshot()[0].chains.length,0);x.api.destroy();

  x=await setup();x.manual();x.energy(false);x.tick(4);x.energy(true);x.tick(5);
  assert.equal(x.casts.length,1);assert.equal(x.countdowns.length,0,'rejected casts must not create a countdown');
  x.tick(24);assert.equal(x.casts.length,2);assert.equal(x.countdowns.length,1);x.api.destroy();

  x=await setup();x.manual();x.world.battleState.curState=0;x.tick(4);
  assert.equal(x.casts.length,1);x.world.battleState.curState=1;x.tick(4);assert.equal(x.casts.length,2);
  await x.api.configure({...x.config,enabled:false});x.tick(8);assert.equal(x.casts.length,2);x.api.destroy();

  x=await setup({positionless:true,period:12});x.manual();x.tick(2);assert.equal(x.casts.length,1);
  x.tick(2.4);assert.equal(x.casts.length,2);assert.equal(x.casts[1].end.x,100);x.api.destroy();

  x=await setup({positionless:true,awakened:true,period:20});x.manual();
  assert.equal(x.api.snapshot()[0].chains[0].active,true);
  assert.equal(x.api.snapshot()[0].chains[0].due,2.4);
  x.tick(12);assert.equal(x.casts[1].skill,111220);assert.equal(x.countdowns.length,1);x.api.destroy();

  x=await setup({overlay:true,cd:2});x.tick(1);assert.equal(x.casts.length,0);
  const panel=x.host.children.find(n=>n.name==='e0e1_battle_assist');assert(panel);
  assert(panel.children[0].Label.string.includes('十绝阵：关闭'));
  panel.handlers.start();panel.handlers.end({});x.tick(2);assert.equal(x.casts[0].key,111100);
  assert.equal(x.countdowns[0].book,111100,'Shijue also needs the official countdown');
  assert.equal(x.casts[0].skill,111108,'Shijue must resolve its current awakening skill');
  assert.equal(x.casts[0].start.y,168,'Shijue must use the official origin');
  x.discover();assert(panel.children[0].Label.string.includes('十绝阵：开启'));
  x.tick(3);assert.equal(x.casts.length,1);x.tick(4);assert.equal(x.casts.length,2);
  x.clearWorlds();x.discover();assert.equal(x.api.snapshot().length,0);assert.equal(panel.isValid,false);x.api.destroy();

  x=await setup({overlay:true});x.manual();let p=x.host.children.find(n=>n.isValid && n.name==='e0e1_battle_assist');
  p.handlers.start();p.handlers.end({});x.tick(4);assert.equal(x.casts.at(-1).key,110300);x.api.destroy();
  console.log('PASS: count, phase, cooldown, location, manual stop, energy, pause, disable, no-position, Shijue toggle, priority, cleanup');
})().catch(e=>{console.error(e);process.exitCode=1;});
