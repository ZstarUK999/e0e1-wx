// 离线验证自动堵门运行时：原生施放与回执、让出控制、斩杀线、合成催办、鬼仆、落点候选、换场清理。
// 只拼 battle_assist 工厂里堵门需要的脚本（不含首领日常），验证单开堵门不缺函数。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let time=1000;
const code=['pve_hand','pve_strategy','pve_ui','gate_runtime'].map(n=>fs.readFileSync('package/plugin_manager/'+n+'.js','utf8')).join('\n');
assert.ok(!/createBossDailyRuntime|startBossTraining/.test(code),'堵门不加载首领任务代码');
const make=vm.runInNewContext(code+';createGateRuntime',{Date:{now:()=>time},console:{warn(){},error(){},info(){}}});

function setup(type,{books=[{cardId:111100},{cardId:111500}],hand=[],pet=null,canUse=()=>true}={}){
  const actions=[], logs=[], kicks=[];
  const logic={cardCountForLimit:hand.length,cardMaxCount:10,curCardCountDown:5,cardCountDownFixed:7,
    specialCardList:books.map(b=>({cd:0,cardLevel:8,...b})),cardScore:new Map([[1,99],[2,99],[3,99],[4,99]]),
    cardList:hand.map(([uid,id])=>({uid,cardId:id})),
    getModifiedSpecialCardCost:()=>new Map(),canUseSpecialCard:(id,skill,end)=>canUse(id,end)};
  const signal=()=>({fns:[],on(fn){this.fns.push(fn)},off(fn){this.fns=this.fns.filter(x=>x!==fn)},dispatch(...a){this.fns.forEach(f=>f(...a))}});
  const stats=new Map([['CardMergeTotal',0],['MaxWave',0]]);
  const world={options:{battleData:{type,toJSON:()=>({leftTeam:{roleId:42,name:'x',team:{1:{}}},type,stageId:5,version:'v'})},stageConfig:{id:5}},
    battleTime:{battleTime:0,timeScale:1},statistics:{get:(k,d)=>stats.get(k)??d},
    getHeroByHeroIndex:()=>({}),getLayerRoot:()=>({}),getPetByHeroIndex:()=>pet};
  const b={world,heroIndex:0,logic};
  world.battleSignal={
    useSkill:{emit(hi,skill,start,end,manual,id,uid){
      actions.push(uid||id);
      if(!world.noReceipt)api.confirm(b,id,uid);
    }},
    playerAutoUseCard:{dispatch(){}},
    cutBossLine:{dispatch:e=>actions.push('cut:'+e.name)},
    touchPetSkill:{dispatch:()=>{actions.push('pet');if(pet && !world.noReceipt)pet.energyComp.petEnergySkillCastCount++;}},
    battleResultSignal:signal(),cardAddSync:signal()
  };
  const node={emit(){assert.fail('不应模拟触摸')}};
  const comp={cardLogic:logic,cardList:hand.map(([uid,id])=>({skillId:id,cardData:{cardState:1,cardId:id,uid}})),
    specialCardList:logic.specialCardList.map(({cardId})=>({cardId,node,cd:0,blockTime:0})),
    tryMergeCard:()=>kicks.push(world.battleTime.battleTime)};
  const line={world,bossEntity:null,isShowLine:false,node_guide:{}};
  const page={battleWorld:world,view:{cardComp:comp},battleWorldView:{bossLineCut:line}};
  const manager={viewParams:{battle:{showing:true,ui:page},guide:{showing:true,cfg:{id:'GuideUI'}}},dialog:{children:[]}};
  const cc={Vec2:class{constructor(x,y){this.x=x;this.y=y}}};
  const modules={consts:{BattleConst:{HERO_INIT_POS:{clone:()=>({})}}},vector:{Vector2:cc.Vec2},energy:'energy',
    helper:{getMergeTargetId:id=>id<60000?id+100:0,getBattleDefaultMonsterPos:()=>1035,getEvolutionSkillId:id=>id,battleSkillViewIndicatorFixBattlePos:p=>p},
    types:{CardItemState:{Common:1}},
    cfg:{SkillType:{ENERGY:9},SkillBookCfg:{getById:id=>({type:id<60000?1:2,quality:1,elementalType:Math.floor(id/10000)%10||1})},SkillCfg:{getById:()=>({})}}};
  const g={UIManager:{ins:manager},console:{info:(tag,text)=>logs.push(JSON.parse(text))}};
  const api=make(g,modules,cc);
  const tick=(dt=1)=>{world.battleTime.battleTime+=dt;time+=200;api.tick(b);};
  return {actions,logs,kicks,logic,world,b,comp,line,manager,api,tick,g,stats,modules};
}

// 非目标战斗零动作；鬼门关、深渊按轮放把两本书都放出。
for(const type of [11,1,4]){const t=setup(type);t.tick();t.tick();assert.deepEqual(t.actions,[]);assert.equal(t.b.gate,undefined);}
for(const type of [6,27,10]){
  const t=setup(type);
  t.tick();t.tick();
  assert.deepEqual(t.actions,[111500,111100],'按堵门顺序轮放');
  assert.equal(t.logs[0].stage,'gate-bind');
  assert.equal(t.g.__e0e1GateSnapshots[type].leftTeam.roleId,42,'实战保存本地阵容');
  assert.equal(t.g.__e0e1GateSnapshots[type].leftTeam.name,undefined,'不存名字');
  // 常驻引导页不挡；弹窗、回放、跳过、拖牌、上限都不出手。
  const before=t.actions.length;
  t.manager.dialog.children=[{active:true}];t.tick();t.manager.dialog.children=[];
  t.world.options.isReplay=true;t.tick();t.world.options.isReplay=false;
  t.world.battleTime.isSkipping=true;t.tick();t.world.battleTime.isSkipping=false;
  t.comp.specialCardList[0].isDragging=true;t.tick();t.comp.specialCardList[0].isDragging=false;
  t.logic.checkSpecialCardUseMax=()=>true;t.tick();t.logic.checkSpecialCardUseMax=()=>false;
  t.manager.viewParams.shop={showing:true,cfg:{id:'ShopUI'},ui:{}};t.tick();delete t.manager.viewParams.shop;
  assert.equal(t.actions.length,before,'让出控制时不出手');
  t.tick();
  assert.equal(t.actions.length,before+1,'恢复后继续轮放');
}

// 接管时关掉游戏自动用牌；非目标战斗不碰玩家的开关。
for(const type of [6,27,10,11]){
  const t=setup(type), autos=[];
  t.world.battleSignal.autoUseSettingsChangedSignal={dispatch:(...a)=>autos.push(a[2])};
  Object.assign(t.comp,{inAuto:true,autoUseTypes:[1],autoUseQuality:[1],refreshAuto:()=>assert.fail('不能改玩家保存的设置')});
  t.tick();t.tick();
  assert.equal(t.comp.inAuto,type===11);
  assert.deepEqual(autos,type===11?[]:[false],'只关一次');
}

// 回执：未确认不重发，5 秒后停止本场并写日志。
{
  const t=setup(27);
  t.world.noReceipt=true;
  t.tick();t.tick();t.tick();
  assert.deepEqual(t.actions,[111500],'未确认不重发');
  time+=6000;t.tick();t.tick();
  assert.ok(t.b.gate.stopped);
  assert.ok(t.logs.some(x=>x.stage==='gate-stop' && /5 秒未确认/.test(x.reason)));
}

// 换世界/换本方/关开关：状态整块丢弃并写摘要，新场从新状态开始。
{
  const t=setup(6);
  t.tick();
  const first=t.b.gate;
  assert.equal(first.used.get(111500),1);
  t.b.heroIndex=1;t.tick();
  assert.notEqual(t.b.gate,first,'换本方新建状态');
  assert.ok(!(t.b.gate.used.get(111500)>=1) || t.b.gate.used.get(111500)===1 && t.b.gate.used.size===1,'施放次数不跨局');assert.ok(t.b.gate.books<=1,'新场只计本场施放');
  assert.ok(t.logs.some(x=>x.stage==='gate-summary' && x.reason==='战场或本方变化' && x.books['111500']===1));
  t.api.close(t.b,'关闭自动堵门');
  assert.equal(t.b.gate,null);
  assert.equal(t.world.battleSignal.cardAddSync.fns.length,0,'撤掉抽牌监听');
  assert.equal(t.world.battleSignal.battleResultSignal.fns.length,0,'撤掉结算监听');
}

// 鬼门关斩杀线：每个真实目标最多一次；原生自动斩杀不接管；待死期间停一般输出；目标死后恢复。深渊不斩。
{
  const t=setup(6,{books:[{cardId:111100}]});
  const boss={name:'饕餮'};
  t.line.isShowLine=true;t.line.bossEntity=boss;
  t.tick();t.tick();
  assert.deepEqual(t.actions,['cut:饕餮'],'斩杀一次，期间不出牌');
  t.line.isShowLine=false;t.b.ghostGate={waitDie:boss};t.tick();
  assert.deepEqual(t.actions,['cut:饕餮'],'待死目标未消失前不出牌');
  t.line.isShowLine=true;t.tick();
  assert.deepEqual(t.actions,['cut:饕餮'],'同一目标不重复斩杀');
  const next={name:'第二只'};t.line.bossEntity=next;t.line.isAutoCut=true;t.tick();
  assert.equal(t.actions.length,1,'原生自动斩杀时不接管');
  t.line.isAutoCut=false;t.tick();
  assert.deepEqual(t.actions,['cut:饕餮','cut:第二只'],'换目标再斩一次');
  t.line.isShowLine=false;boss.compDead=true;t.b.ghostGate={waitDie:boss};t.tick();
  assert.equal(t.actions.at(-1),111100,'目标死后恢复一般输出');
  t.world.battleSignal.battleResultSignal.dispatch(t.world,{isWin:true});
  t.api.close(t.b);
  const sum=t.logs.find(x=>x.stage==='gate-summary');
  assert.equal(sum.cuts,2);assert.deepEqual(sum.result.win,true);
  const abyss=setup(27,{books:[{cardId:111100}]});
  abyss.line.isShowLine=true;abyss.line.bossEntity=boss;abyss.tick();
  assert.deepEqual(abyss.actions,[111100],'深渊不走斩杀分支');
}

// 三张可合成：每战斗秒催一次原生合成，期间不动三张；停滞后只打三张以外的牌。
{
  const hand=[[1,21100],[2,21100],[3,21100],[4,31100],[5,41100],[6,41200],[7,21200],[8,31200],[9,41300],[10,31300]];
  const t=setup(27,{books:[],hand});
  t.logic.curCardCountDown=0.1;
  t.tick(0.5);t.tick(0.5);t.tick(0.5);
  assert.deepEqual(t.actions,[],'等合成');
  assert.deepEqual(t.kicks,[0.5,1.5],'每战斗秒最多催一次');
  t.tick(1.5);
  assert.equal(t.actions.length,1,'超过 2 秒停滞后腾位');
  assert.ok(![1,2,3].includes(t.actions[0]),'不动三合一的 UID');
}

// 鬼仆：就绪即放，以施放计数确认；无回执 5 秒停用本局鬼仆，不阻塞出牌。
{
  const recipe={executing:false,cd:0,cdTimer:0};
  const energyComp={petEnergySkillCastCount:0,energy:100,checkCanUseEnergy:()=>true};
  const pet={compPet:{config:{id:410},linkedEnergySkills:[]},compSkillAssistant:{typeSkills:new Map([[9,[recipe]]]),allSkills:new Map()},
    getComponent:()=>energyComp,energyComp};
  const t=setup(27,{books:[],pet});
  t.tick();t.tick();t.tick();
  assert.deepEqual(t.actions,['pet','pet'],'确认后下一次就绪再放');
  assert.equal(t.b.gate.petUses,1,'第二次还在等回执');
  t.world.noReceipt=true;t.tick();t.tick();
  assert.deepEqual(t.actions,['pet','pet','pet'],'未确认不重放');
  time+=6000;t.tick();t.tick();
  assert.ok(t.b.gate.petDisabled && /未确认/.test(t.b.gate.petWarning));
}

// 出怪口落点不合法时换入口附近的候选点，不跟怪满场移动。
{
  const t=setup(6,{books:[{cardId:111300}],canUse:(id,end)=>end.y===180});
  t.tick();
  assert.deepEqual(t.actions,[111300]);
  const all=setup(6,{books:[{cardId:111300}],canUse:()=>false});
  all.tick();all.tick();
  assert.deepEqual(all.actions,[],'候选点都不行就不放');
}

// 满手错过定时抽牌按倒计时重置推算。
{
  const t=setup(27,{books:[],hand:[[1,21100],[2,31100]]});
  t.logic.cardMaxCount=2;t.logic.curCardCountDown=0.2;
  t.tick();
  t.logic.curCardCountDown=7;t.tick();
  assert.equal(t.b.gate.stats.fullLoss,1);
}
// 彼岸花：到手就放在主角身前，先于天书；怪漏到主角附近时先留着，走开或满手快抽牌时才放；普通符咒落点不变。
{
  const flower=(type,x,extra=[],book=true)=>{
    const t=setup(type,{books:book?[{cardId:111100}]:[],hand:[[7,61200],...extra]}), ends=[];
    const emit=t.world.battleSignal.useSkill.emit;
    t.world.battleSignal.useSkill.emit=(...a)=>{ends.push([a[6]||a[5],a[3].x]);emit(...a);};
    const foe={transform:{position:{x}}};
    t.world.sceneEntity={getComponent:()=>({pickupMonsters:[foe]})};
    t.modules.context={CompBattleContext:{}};
    return {...t,ends,foe};
  };
  for(const type of [6,27,10]){
    const t=flower(type,900,[[1,21100]]);t.tick();
    assert.deepEqual(t.ends,[[7,0]],'手牌没满也立刻放，落点最左');
  }
  const near=flower(27,150,[],false);near.tick();
  assert.deepEqual(near.ends,[],'怪在主角附近先留着');
  near.foe.compDead=true;near.tick();
  assert.deepEqual(near.ends,[[7,0]],'怪清掉就放');
  const full=flower(27,150,[[1,21100]],false);full.logic.cardMaxCount=2;full.logic.curCardCountDown=0.1;full.tick();
  assert.deepEqual(full.ends,[[7,0]],'满手快抽牌时放，仍在最左');
  const other=flower(27,900,[],false);other.comp.cardList[0].cardData.cardId=21100;other.logic.cardList[0].cardId=21100;
  other.logic.cardMaxCount=1;other.logic.curCardCountDown=0.1;other.tick();
  assert.deepEqual(other.ends,[[7,990]],'普通符咒仍打出怪口');
}
console.log('通过：非目标零动作、轮放、让出控制、回执超时、换场清理、斩杀线每目标一次、合成催办、鬼仆回执、落点候选、满手损失、单开堵门');
