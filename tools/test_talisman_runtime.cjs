// 符咒自动管理：按四系×品质保留、腾位与直接打出、与首领/自动堵门互不影响、游戏自动用牌的屏蔽与还原。
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const read=n=>fs.readFileSync(path.join(__dirname,'../package/plugin_manager',n+'.js'),'utf8');
const KEEP={1:[4],2:[4],3:[4],4:[4]};

async function setup({type=1,hand=[],talisman={enabled:true,keep:KEEP},assist={},drawIn=0.1,capacity=10,bonus=0,native=null}={}){
  let clock=1000,interval=null,worlds=[];
  const plays=[],autos=[],kicks=[],errors=[],state={reject:false,target:{x:300,y:50},banned:false};
  class SystemCardLogic{} class SystemCardAutoUse{}
  const signal=()=>({fns:[],on(f,o){this.fns.push([f,o]);},off(f){this.fns=this.fns.filter(x=>x[0]!==f);},dispatch(...a){for(const [f,o] of this.fns.slice())f.apply(o,a);}});
  // 牌号 = 系别万位(2火3水4土5风) + 品质千位。
  const book=id=>id>=110000?{type:2}:id>=60000?{type:1,elementalType:0,quality:4}:{type:1,elementalType:Math.floor(id/10000)-1,quality:Math.floor(id/1000)%10};
  const logic={heroIndex:0,cardList:hand.map((id,i)=>({uid:i+1,cardId:id})),specialCardList:[],cardMaxCount:capacity,
    curCardCountDown:drawIn,orangeCardUseAddNumber:bonus,canUseSpecialCard:()=>true,useSpecialCardNum:0,get cardCountForLimit(){return this.cardList.length;}};
  const system={cardLogics:[logic],onTick(){}};
  const auto={autoUseConfig:{inAuto:false,autoUseTypes:[],autoUseQuality:[],autoUseArtifact:false,...native},
    isSkillAutoUseBaned:()=>state.banned,findValidTargetPosition:()=>state.target};
  const world={options:{battleData:{type,id:'t'}},battleState:{curState:1},battleTime:{battleTime:0,timeScale:1},
    systemManager:{getSystem:t=>t===SystemCardAutoUse?auto:system},getFightHero:()=>({})};
  const sig=world.battleSignal={battleUseSkill:signal(),showBossWaitDieLine:signal(),phaseMaxWave:signal(),autoUseSettingsChangedSignal:signal(),cardAddSync:signal(),rewardCardSignal:signal(),
    playerAutoUseCard:{dispatch(){}},useSkill:{emit(hi,skill,start,end,manual,id,uid){
      if(state.reject)return;
      const i=logic.cardList.findIndex(c=>c.uid===uid);plays.push({id,uid,x:end.x});
      logic.cardList.splice(i,1);comp.cardList=comp.cardList.filter(c=>c.cardData.uid!==uid);
      sig.battleUseSkill.dispatch(hi,skill,start,end,manual,id,uid);
    }}};
  sig.autoUseSettingsChangedSignal.on((types,quality,on,artifact)=>{
    autos.push([types,on,artifact]);Object.assign(auto.autoUseConfig,{autoUseTypes:types,autoUseQuality:quality,inAuto:on,autoUseArtifact:artifact});});
  const comp={cardLogic:logic,specialCardList:[],cardList:hand.map((id,i)=>({skillId:id,cardData:{uid:i+1,cardId:id,cardState:1}})),
    inAuto:false,...native,tryMergeCard:()=>kicks.push(1),refreshAuto:()=>assert.fail('不能改玩家保存的设置')};
  const manager={viewParams:{battle:{ui:{battleWorld:world,view:{cardComp:comp}}}},dialog:{children:[]}};
  const modules={'battle-manager.ts':{BattleManager:{ins:{getBattles:()=>worlds}}},'system-card-logic.ts':{SystemCardLogic},
    'system-card-auto-use.ts':{SystemCardAutoUse},'ui-battle-base.ts':{UIBattleBase:class{}},'boos-line-cut.ts':{},'comp-hero.ts':{},
    'configs.ts':{SkillBookCfg:{getById:book}},'types-battle.ts':{BattleState:{Running:1,KO:6},CardItemState:{Common:1,Draging:2}},
    'vector2.ts':{Vector2:class{constructor(x,y){this.x=x;this.y=y;}}},'battle-const.ts':{BattleConst:{SCREEN_WIDTH:1000,HERO_INIT_POS:{clone:()=>({})}}},
    'battle-helper.ts':{battleHelper:{isFrameSyncType:()=>false,isServerResultPvpType:t=>t===19,getLocalHeroIndex:()=>0,
      getMergeTargetId:id=>book(id).quality<4?id+1000:0,battleSkillViewIndicatorFixBattlePos:p=>p}},cc:{}};
  const imported=[];
  const g={console:{info(){}},UIManager:{ins:manager},System:{import:async n=>(imported.push(n=n.split('/').pop()),modules[n])}};
  const gate=[];
  const ctx={console:{...console,error:(...a)=>errors.push(a)},Date:{now:()=>clock},setInterval:f=>(interval=f,1),clearInterval:()=>{interval=null;},
    createGateRuntime:()=>({tick:b=>{b.gate=1;gate.push(1);},close(b){b.gate=null;},confirm(){}})};
  vm.createContext(ctx);
  vm.runInContext(['pve_hand','pve_strategy','pve_ui','talisman_runtime','battle_assist_runtime'].map(read).join('\n')+'\nthis.make=createBattleAssistRuntime;',ctx);
  const api=ctx.make(g,false),config={enabled:false,gate_auto:false,books:{},...assist,talisman};
  await api.configure(config);worlds=[world];interval?.();
  return {auto,api,config,plays,autos,kicks,errors,state,world,logic,comp,manager,gate,imported,g,timer:()=>interval,
    tick(n=1){for(let i=0;i<n;i++){clock+=400;world.battleTime.battleTime+=0.05;system.onTick(.05);}},
    end(){world.battleState.curState=6;worlds=[];interval?.();}};
}
const ids=t=>t.plays.map(p=>p.id);

(async()=>{
  // PVE辅助总开关关着也工作；满手快抽牌时打一张没保留的，保留的始终不动。
  {
    const t=await setup({hand:[24000,24000,34000,21000,31000],capacity:5});
    t.tick(5);
    assert.equal(t.plays.length,1,'腾出一格就停');
    assert.ok([21000,31000].includes(ids(t)[0]));
    assert.equal(t.api.speedAllowed(t.world),false,'不顺带打开其它功能');
    assert.deepEqual(t.errors,[]);
  }
  // 没到抽牌时间或牌位有空：可合成的牌先留着。
  for(const extra of [{capacity:3,drawIn:5},{capacity:6}]){
    const t=await setup({hand:[21000,31000,42000],...extra});t.tick(5);assert.deepEqual(ids(t),[]);
  }
  // 射程内没有怪：满手快抽牌时照样腾一格，瞄准最近的怪，没有怪放射程边缘；没到时间或有空位就等怪来。
  for(const [monsters,x] of [[[900,700,5000],700],[[],400],[[5000],400]]){
    const t=await setup({hand:[21000,31000,34000],capacity:3,talisman:{enabled:true,keep:{2:[4]}}});
    t.state.target=null;t.auto.playerAtkl=400;
    t.world.sceneEntity={battleContext:{pickupMonsters:monsters.map(x=>({transform:{position:{x,y:0}}}))}};
    t.tick(5);assert.equal(t.plays.length,1);assert.equal(t.plays[0].x,x);assert.notEqual(ids(t)[0],34000);
    t.end();assert.equal(t.g.__e0e1TalismanLog.items.at(-1).far,1);
  }
  for(const extra of [{capacity:2,drawIn:5},{capacity:6}]){
    const t=await setup({hand:[34000,21000],...extra,talisman:{enabled:true,keep:{}}});
    t.state.target=null;t.tick(5);assert.deepEqual(ids(t),[]);
  }
  // 同一品质按系别分别保留：火紫保留、水紫不保留。
  {
    const t=await setup({hand:[23000,33000],capacity:2,talisman:{enabled:true,keep:{1:[3],2:[],3:[],4:[]}}});
    t.tick(5);assert.deepEqual(ids(t),[33000]);
  }
  // 全部保留：满手也不出牌。
  {
    const t=await setup({hand:[21000,31000],capacity:2,talisman:{enabled:true,keep:{1:[1],2:[1],3:[],4:[]}}});
    t.tick(5);assert.deepEqual(ids(t),[]);
  }
  // 没保留的橙符不能再合成，直接打；连抽放不下时先等。彼岸花不在设置里，不碰。
  {
    const t=await setup({hand:[24000,34000,61000],drawIn:5,talisman:{enabled:true,keep:{1:[4],2:[],3:[],4:[]}}});
    t.tick(5);assert.deepEqual(ids(t),[34000]);
    const full=await setup({hand:[34000,21000],capacity:2,drawIn:5,bonus:2,talisman:{enabled:true,keep:{}}});
    full.tick(5);assert.deepEqual(ids(full),[]);
  }
  // 三张同名：不拆开，催游戏合成；勾了保留也照样合成。
  for(const keep of [{},{1:[1]}]){
    const t=await setup({hand:[21000,21000,21000],capacity:3,talisman:{enabled:true,keep}});
    t.tick(3);assert.deepEqual(ids(t),[]);assert.ok(t.kicks.length);
  }
  // 对子比散牌晚打。
  {
    const t=await setup({hand:[21000,21000,31000],capacity:3});t.tick(1);assert.deepEqual(ids(t),[31000]);
  }
  // 落点：普通牌瞄准进入射程的怪；石犼类放在身前。
  {
    const t=await setup({hand:[43000,31000],capacity:1,talisman:{enabled:true,keep:{}}});
    t.tick(3);assert.deepEqual(Object.fromEntries(t.plays.map(p=>[p.id,p.x])),{43000:100,31000:300});
  }
  // 符咒封禁、弹窗、拖牌、暂停时不出牌，恢复后继续。
  {
    const t=await setup({hand:[21000,31000],capacity:2});
    t.state.banned=true;t.tick();t.state.banned=false;
    t.manager.dialog.children=[{active:true}];t.tick();t.manager.dialog.children=[];
    t.comp.cardList[0].cardData.cardState=2;t.tick();t.comp.cardList[0].cardData.cardState=1;
    t.world.isPaused=true;t.tick();t.world.isPaused=false;
    assert.deepEqual(ids(t),[]);t.tick();assert.equal(t.plays.length,1);
  }
  // 首领与 PVP 不接管，也不碰游戏自动用牌。
  for(const type of [4,9,12,14,17,19]){
    const t=await setup({type,hand:[21000,31000],capacity:2,native:{inAuto:true,autoUseTypes:[1,5],autoUseQuality:[1]}});
    t.tick(3);assert.deepEqual(ids(t),[]);assert.deepEqual(t.autos,[]);
  }
  // 首领日常占用的战场不接管；自动堵门（手动开关或日常接管）优先。
  {
    const t=await setup({hand:[21000,31000],capacity:2});
    t.g.__e0e1BossDaily={owns:()=>true};t.tick(3);assert.deepEqual(ids(t),[]);
    const gate=await setup({type:27,hand:[21000,31000],capacity:2,assist:{enabled:true,gate_auto:true}});
    gate.tick(2);assert.deepEqual(ids(gate),[]);assert.equal(gate.gate.length,2);
    const daily=await setup({type:27,hand:[21000,31000],capacity:2});
    await daily.api.holdGate(true);daily.tick(2);assert.deepEqual(ids(daily),[]);assert.equal(daily.gate.length,2);
    // 没开自动堵门的手动深渊由符咒管理接手。
    const manual=await setup({type:27,hand:[21000,31000],capacity:2});manual.tick(2);assert.equal(manual.plays.length,1);
  }
  // 游戏自动用牌：只去掉四系符咒，保留鬼仆与法器；玩家改设置后再次去掉；中途关开关还原。
  {
    const t=await setup({hand:[24000],native:{inAuto:true,autoUseTypes:[1,2,5],autoUseQuality:[1,4],autoUseArtifact:true}});
    t.tick(3);assert.deepEqual(t.autos,[[[5],true,true]]);
    assert.deepEqual(t.comp.autoUseTypes,[1,2,5],'界面和保存的设置不变');
    t.comp.autoUseTypes=[3,5];t.world.battleSignal.autoUseSettingsChangedSignal.dispatch([3,5],[1],true,true);
    t.tick();assert.deepEqual(t.autos.at(-1),[[5],true,true]);
    await t.api.configure({...t.config,talisman:{...t.config.talisman,enabled:false}});
    assert.deepEqual(t.autos.at(-1),[[3,5],true,true]);assert.equal(t.timer(),null);
    const ended=await setup({hand:[24000],native:{inAuto:true,autoUseTypes:[1],autoUseQuality:[1]}});
    ended.tick();ended.end();assert.equal(ended.autos.length,1,'战斗结束不再派发');
  }
  // 对局中改保留设置立即生效。
  {
    const t=await setup({hand:[21000],capacity:1,talisman:{enabled:true,keep:{1:[1]}}});
    t.tick(2);assert.deepEqual(ids(t),[]);
    await t.api.configure({...t.config,talisman:{enabled:true,keep:{}}});t.tick();assert.deepEqual(ids(t),[21000]);
  }
  // 游戏没接受的牌先跳过，不影响其它牌；隔 3 战斗秒再试。
  {
    const t=await setup({hand:[34000,44000],drawIn:5,talisman:{enabled:true,keep:{}}});
    t.state.reject=true;t.tick();t.state.reject=false;t.tick(3);assert.equal(t.plays.length,1);
    t.tick(80);assert.equal(t.plays.length,2);t.end();
    const log=Array.from(t.g.__e0e1TalismanLog.items);assert.deepEqual(log.map(x=>x.event),['rejected','summary']);assert.equal(log[1].rejected,1);
  }
  // 满手作废的牌逐张记录：定时抽牌、怪物掉落、当时没腾位的原因；正常入手不记，结束后不再监听。
  {
    const t=await setup({hand:[34000,54000],capacity:2,drawIn:0.1,talisman:{enabled:true,keep:{2:[4],4:[4]}}});
    const sig=t.world.battleSignal, items=()=>Array.from(t.g.__e0e1TalismanLog?.items||[]);
    t.logic.cardDrawRuntime={forceCardId:[21000]};
    t.tick(2);
    t.logic.curCardCountDown=8;t.tick();
    sig.rewardCardSignal.dispatch(31000,{});
    assert.deepEqual(items().map(x=>[x.source,x.cardId,x.why]),[['timed',21000,'手里都是保留的牌'],['drop',31000,'手里都是保留的牌']]);
    // 正好放进最后一格：手牌满了，但有入手通知。
    sig.cardAddSync.dispatch(0,{cardId:31000},5);sig.rewardCardSignal.dispatch(31000,{});
    t.logic.curCardCountDown=0.1;t.tick();sig.cardAddSync.dispatch(0,{cardId:21000},2);t.logic.curCardCountDown=8;t.tick();
    assert.equal(items().length,2);
    t.end();
    assert.deepEqual([items().at(-1).lostTimed,items().at(-1).lostDrop],[1,1]);
    assert.equal(sig.cardAddSync.fns.length+sig.rewardCardSignal.fns.length,0);
    assert.ok(items().every((x,i,a)=>!i || x.seq>a[i-1].seq));
  }
  // 没开启时不加载额外模块、不接管。
  {
    const t=await setup({hand:[21000],capacity:1,assist:{enabled:true},talisman:{enabled:false,keep:{}}});
    t.tick(3);assert.deepEqual(ids(t),[]);assert.ok(!t.imported.includes('system-card-auto-use.ts'));
  }
  console.log('talisman runtime ok');
})().catch(e=>{console.error(e);process.exit(1);});
